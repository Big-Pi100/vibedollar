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
import time  # 2026-09-02 系统审查 2.7 修复: 缺 import time — 补料 L241 NameError 静默吞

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
objection 时输出 category: 封号|联系障碍|定价|功能|信任|迁移|数据
只输出 JSON: {"type": "objection|thanks|trial|irrelevant",
              "category": "7 类之一 (非 objection 时空)", "reason": "一句话理由"}"""

DRAFT_PROMPT = """你是邮件跟进起草器。为收到的回复写跟进回复。

原则 (v4.4 口径 — 保密红线):
  - 尊重真实用户 — 感谢对方时间 — 不推销不施压
  - 只讲价值: "public Reddit threads" / "leads with the reason each one
    matters" — 不泄露方法 (不提关键词扩展/监控机制/内部环节)
  - 低压力出口: "No worries if it's not relevant — no need to reply."
  - 简洁 ≤80 词; 全英文; 无 AI 味 (不用 Furthermore/Moreover/delve)
输出纯文本回复 (无主题行)。"""

HONEST_FALLBACK = (
    "Honestly, that's a fair question and I don't have a solid answer "
    "for that one yet. Let me check with the team and get back to you "
    "properly — I'd rather not hand you a guess.\n\n"
    "No worries if it's not relevant — no need to reply."
)


def _match_kb(mk, objection_text: str, category: str = "") -> dict | None:
    """知识库匹配 (元认知层①): 关键词重叠 OR 同类别 — solution 非空最高置信。

    跨语言兼容 (2026-08-31 实测: 知识库条目可能中文提炼 — 英文回复关键词
    重叠 0 → 加 category 维度): 重叠 ≥2 或 (category 相同 AND 重叠 ≥1)。
    置信分级 (②): verified=1 > source=inbound > community。"""
    if not objection_text:
        return None
    words = set(re.findall(r"[a-z]{4,}", objection_text.lower()))
    try:
        rows = mk.execute(
            "SELECT id, category, objection, solution, source, verified "
            "FROM objection_kb WHERE solution != ''").fetchall()
    except Exception:  # noqa: BLE001
        return None
    best = None
    for r in rows:
        kw = set(re.findall(r"[a-z]{4,}", str(r["objection"]).lower()))
        overlap = len(words & kw)
        same_cat = bool(category) and str(r["category"]) == category
        if overlap < 2 and not (same_cat and overlap >= 1):
            continue
        lvl = 3 if r["verified"] else (2 if r["source"] == "inbound" else 1)
        if best is None or lvl > best["_lvl"]:
            best = {**dict(r), "_lvl": lvl}
    return best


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


def _draft_reply(rt: str, subject: str, body: str, kb: dict | None = None) -> str:
    if kb and kb.get("solution"):
        # 元认知层②: 知识库方案可用 — 带社区方案上下文针对性起草 (不编造)
        ctx = (f"回复类型: {rt}\n原主题: {subject}\n原始回复:\n{body[:1000]}\n\n"
               f"知识库方案 (社区提炼 — 引用其思路 — 不照抄):\n"
               f"{str(kb.get('solution'))[:600]}\n\n请写跟进回复 (≤80 词):")
        return _llm_text(DRAFT_PROMPT, ctx, max_tokens=300).strip()
    ctx = (f"回复类型: {rt}\n原主题: {subject}\n原始回复:\n{body[:1200]}\n\n请写跟进回复:")
    return _llm_text(DRAFT_PROMPT, ctx, max_tokens=300).strip()


def _reply_validate(reply: str) -> list[str]:
    """2.8 (2026-09-02 audit 修复): B3 回复质量校验 (词数/语种/humanizer —
    A2 同标准 — 报告不硬拦 — 人工审兜底)。"""
    issues = []
    words = [w for w in re.split(r"\s+", str(reply)) if w.strip()]
    if len(words) > 80:
        issues.append(f"词数 {len(words)} (>80)")
    non_ascii = sum(1 for c in str(reply) if ord(c) >= 128) / max(len(str(reply)), 1)
    if non_ascii > 0.02:
        issues.append(f"非英文 {non_ascii:.0%}")
    em = str(reply).count("—")
    if em > 0:
        issues.append(f"em dash {em}")
    for pat in ("In conclusion", "Furthermore", "Moreover", "delve", "testament"):
        if pat in str(reply):
            issues.append(f"AI 措辞 '{pat}'")
    return issues


def main() -> None:
    ap = argparse.ArgumentParser(description="B3 跟进执行器")
    ap.add_argument("--list", action="store_true", help="列未处理跟进候选")
    ap.add_argument("--process", type=int, default=0, help="处理前 N 条 (0=全部)")
    ap.add_argument("--send", type=int, default=0, help="发送已审跟进 (emails id)")
    args = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn  # PG
    import marketing_db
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
        # R-10 (2026-09-02 rereview): 原用 sender= — outreach_mail.send 签名
        # 是 from_addr — TypeError 必崩 (B3 人工发送死路径) — 修正参数名
        r = _send(e["to_addr"], e["subject"], e["body"], from_addr="hello@vibedollar.net")
        if not r or not r.get("ok"):
            sys.exit(f"ERROR: 发送失败: {str(r)[:120]} (不降级)")
        update_email_status(args.send, "sent",
                            {"resend_id": r.get("id") or r.get("message_id") or ""})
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
            # R-12 (2026-09-02 rereview): 退订意图识别 — 原 unsubscribe/退订
            # 回复被当 irrelevant 跳过 — stop_contact 表恒空 — B1 检查空转 —
            # 退订合规红线失效。命中 → 写 stop_contact + 关停该地址所有邮件
            _unsub_text = (str(c["subject"]) + " " + str(c["body"])).lower()
            if any(w in _unsub_text for w in
                   ("unsubscribe", "退订", "stop email", "remove me",
                    "no more emails", "don't email", "dont email",
                    "take me off")):
                try:
                    from marketing_db import add_stop_contact
                    add_stop_contact(c["sender"], reason="用户退订 (inbound)")
                    mkU = marketing_db.connect()
                    mkU.execute(
                        "UPDATE emails SET status='closed', updated_at=? "
                        "WHERE to_addr=? AND status IN ('sent','approved',"
                        "'draft','needs_human')",
                        (time.strftime("%Y-%m-%d %H:%M:%S"), c["sender"]))
                    mkU.commit()
                    mkU.close()
                    conn.execute(
                        "UPDATE inbound_mail SET processed=1 WHERE id=?",
                        (c["id"],))
                    conn.commit()
                    print(f"  🚫 # {c['id']} 用户退订 — stop_contact + 关停 "
                          f"{c['sender'][:40]}")
                except Exception as _ue:  # noqa: BLE001
                    print(f"  ⚠️ 退订处理失败: {str(_ue)[:60]}")
                continue
            if rt == "irrelevant":
                conn.execute("UPDATE inbound_mail SET processed=1 WHERE id=?", (c["id"],))
                conn.commit()
                print(f"  # {c['id']} 不相关 — 标记 processed 跳过")
                continue
            reply = _draft_reply(rt, c["subject"], c["body"])
            # 元认知层 (2026-08-31 用户定调 — 不编造红线): objection 类 →
            # 匹配知识库 → 方案起草 / 诚实兜底 + needs_human + 补料
            dl_extra = {}
            if rt == "objection":
                mk = marketing_db.connect()
                kb = _match_kb(mk, c["body"], str(cl.get("category") or ""))
                if kb:
                    reply = _draft_reply(rt, c["subject"], c["body"], kb=kb)
                    dl_extra = {"kb_id": kb["id"], "kb_solution": str(kb["solution"])[:80]}
                    try:  # 采纳率 usage 侧 (缺口 C — 2026-08-31 review 补)
                        mk.execute("UPDATE objection_kb SET usage_count = usage_count + 1 "
                                   "WHERE id = ?", (kb["id"],))
                        mk.commit()
                    except Exception:  # noqa: BLE001
                        pass
                    print(f"  # {c['id']} 知识库命中 #{kb['id']} ({kb['category']}) — usage+1")
                else:
                    reply = HONEST_FALLBACK
                    dl_extra = {"kb": "none", "fallback": "honest"}
                    # 补料 (③c): 记 objection_kb — solution 空 — verified=0 —
                    # builder 持续找方案 (找不到保持未解决状态)
                    try:
                        import hashlib as _hl
                        _obj = re.sub(r"\s+", " ", str(c["body"])[:300].strip())
                        _h = _hl.md5(_obj.lower().encode("utf-8")).hexdigest()
                        dup = mk.execute(
                            "SELECT 1 FROM objection_kb WHERE objection_hash=?",
                            (_h,)).fetchone()
                        if not dup:
                            mk.execute(
                                "INSERT INTO objection_kb (category, objection, "
                                "objection_hash, solution, evidence_urls, "
                                "source_sub, source_id, source, created_at) "
                                "VALUES (?,?,?,?,?,?,?,?,?)",
                                (cl.get("category") or "功能", _obj[:500], _h, "",
                                 "[]", "inbound", str(c["id"]), "inbound",
                                 time.strftime("%Y-%m-%d %H:%M:%S")))
                            mk.commit()
                            print(f"  # {c['id']} 障碍已补料入库 (solution 空 — 待方案)")
                    except Exception as _e:  # noqa: BLE001
                        print(f"  ⚠️ 补料失败: {str(_e)[:60]}")
                mk.close()
            subj = "Re: " + re.sub(r"^Re:\s*", "", str(c["subject"])).strip()
            # 2.8: 回复质量校验 (提示不硬拦 — 人工审兜底 — 记录 issues)
            _rq = _reply_validate(reply)
            if _rq:
                print(f"  ⚠️ 回复质量: {'; '.join(_rq)}")
            eid = insert_email(
                subject=subj[:200], body=reply, to_addr=c["sender"],
                product="(followup)",
                evidence=[],  # 跟进无证据帖
                decision_log={"source": "followup", "inbound_id": c["id"],
                              "type": rt, "reason": cl.get("reason", "")[:100],
                              "quality": _rq, **dl_extra})
            if rt == "objection" and dl_extra.get("kb") == "none":
                # 诚实兜底 → needs_human (元认知③b — 人工回复队列)
                update_email_status(eid, "needs_human", None)
                print(f"  ⚠️ #{eid} 无知识库方案 — needs_human (人工回复队列)")
            print(f"  ✅ 草稿 #{eid} ({rt}): {subj[:40]} → {c['sender'][:30]}")
            # R-11 (2026-09-02 rereview): 真实回复 → 回写原 sent 邮件标 replied
            # (全仓无 replied 写入方 → D2 回复率恒 0 / B4 误释放 / C2 半实现)
            # 匹配: 该回复者 (sender) 最新一条 sent 邮件 (to_addr=sender)
            try:
                _mkR = marketing_db.connect()
                _orig = _mkR.execute(
                    "SELECT id, decision_log FROM emails WHERE to_addr=? "
                    "AND status='sent' ORDER BY id DESC LIMIT 1",
                    (c["sender"],)).fetchone()
                if _orig:
                    import json as _j
                    _dl = {}
                    try:
                        _dl = _j.loads(_orig["decision_log"] or "{}")
                    except Exception:  # noqa: BLE001
                        _dl = {}
                    _dl["reply_draft"] = eid
                    _dl["inbound_id"] = c["id"]
                    _dl["replied_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    _mkR.execute(
                        "UPDATE emails SET status='replied', decision_log=?, "
                        "updated_at=? WHERE id=?",
                        (_j.dumps(_dl, ensure_ascii=False),
                         time.strftime("%Y-%m-%d %H:%M:%S"), _orig["id"]))
                    _mkR.commit()
                    print(f"  ↪ 原邮件 #{_orig['id']} → replied (回复数据回流 D2)")
                _mkR.close()
            except Exception as _re:  # noqa: BLE001 — 回写失败不阻断主流程
                print(f"  ⚠️ replied 回写失败: {str(_re)[:60]}")
            # 采纳率反馈 (缺口 C effective 侧 — 轻量 — 2026-08-31 review): 该 sender
            # 历史 followup 用过知识库方案 → 本次继续对话 = 有回应 → effective_count+1
            try:
                _mk2 = marketing_db.connect()
                _hist = _mk2.execute(
                    "SELECT decision_log FROM emails WHERE to_addr=? AND "
                    "decision_log LIKE '%kb_id%' ORDER BY id DESC LIMIT 1",
                    (c["sender"],)).fetchone()
                if _hist:
                    _kid = (json.loads(_hist["decision_log"] or "{}") or {}).get("kb_id")
                    if _kid:
                        _mk2.execute("UPDATE objection_kb SET effective_count = "
                                     "effective_count + 1 WHERE id = ?", (_kid,))
                        _mk2.commit()
                        print(f"  # {c['id']} 客户继续对话 — kb #{_kid} effective+1")
                _mk2.close()
            except Exception:  # noqa: BLE001
                pass
            # 落库后置 processed (防下次重跑重复处理 — 2026-08-31 review)
            conn.execute("UPDATE inbound_mail SET processed=1 WHERE id=?", (c["id"],))
            conn.commit()
            made += 1
        except Exception as e:  # noqa: BLE001
            sys.exit(f"ERROR: 处理 #{c['id']} 失败: {str(e)[:120]} (不降级)")
    conn.close()
    print(f"\n跟进草稿 {made} 条 → 人工审 (approve_drafts --list/--show) → --send 发送")


if __name__ == "__main__":
    main()
