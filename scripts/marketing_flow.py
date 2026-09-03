#!/usr/bin/env python3
"""C1 主调度 marketing_flow — 每日 06:00 一键跑全链 (P5 编排)。

设计 (主文档 C1):
  阶段3 决策: 判真同步 (lead_judge_sync) → A1 选材 → A2 草稿 → 内容链 A3+B2
  阶段4 执行: B1 发送 approved (配额内) → B3 跟进检测 (objection 草稿化)
  阶段5 反馈: 指标聚合 (C3 轻量 — emails/inbound/lead 计数 → decisions)
  阶段6 补给: post_store 90 天衰减防回归 — L1 sub 每日增量拉新 (审计 1.6)
  阶段2b 素材评分 mkt_scoring: 已退役 (2026-09-02 — lead_judge_sync 承担
    领→评→交还 — 判真单点化后其 LLM 判真废弃) — 手动 --stage 2b 保留

人工介入点 (C2 状态机 — 不进 C1): 审批 (approve_drafts CLI/Bd 控制台) —
C1 只发 approved 邮件 (B1 自带检查) — objection 跟进草稿化待人工审。

容错: 每阶段独立 try — 失败记 run_log 不阻断后续。幂等: 各模块自身幂等
(status 流转) — cron 重跑安全。

用法 (VPS cron 每日 06:00):
  python marketing_flow.py [--stage 3|4|5|6] [--dry-run]
"""
import argparse
import json
import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

PY = os.path.join(ROOT, "venv", "bin", "python") if os.path.isdir(
    os.path.join(ROOT, "venv")) else sys.executable
LOG = "/opt/vibedollar/marketing/flow.log" if os.path.isdir("/opt/vibedollar") \
    else os.path.join(ROOT, "data", "marketing", "flow.log")


def _run(name: str, args: list[str], timeout: int = 300) -> dict:
    """调子模块 (隔离 + 独立容错)。"""
    t0 = time.time()
    try:
        r = subprocess.run([PY, os.path.join(_HERE, name), *args],
                           capture_output=True, text=True, timeout=timeout)
        ok = r.returncode == 0
        tail = (r.stdout or "").strip().splitlines()[-3:]
        return {"ok": ok, "code": r.returncode, "tail": tail,
                "sec": round(time.time() - t0, 1)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": -1, "tail": [str(e)[:80]],
                "sec": round(time.time() - t0, 1)}


def _log(stage: str, results: dict) -> None:
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {stage} "
                f"{json.dumps(results, ensure_ascii=False)}\n")


def stage_2b(dry: bool) -> dict:
    """[已退役 — 2026-09-02 用户定调] 素材评分 mkt_scoring — 领→评→交还
    由 lead_judge_sync 承担 (判真单点化后 mkt_scoring 的 LLM 判真废弃 +
    lead_judge_sync 先领空 new 候选 — 同功能双跑冲突)。保留手动入口
    (--stage 2b 应急用) — 默认 all 不含本阶段。"""
    if dry:
        return {"ok": True, "dry": True,
                "note": "阶段2b 已退役 (mkt_scoring — lead_judge_sync 承担)"}
    return _run("mkt_scoring.py", [], timeout=400)


FLOW_STATS = {"llm_calls": 0}  # 营销 KPI — 当日 LLM 调用计数 (2026-08-31)


def stage_3(dry: bool) -> dict:
    """决策: 判真同步 → A1 选材 → A2 草稿 + 内容链 (A3 选题 → B2 生成正文)。

    2026-09-02 系统审查 1.3 修复: 内容链补入编排 — 否则 A3 产 title-only
    draft 无人生成正文 (content_approve 要求 body) — 内容链停 draft 静默。
    2026-09-02 阶段3 (用户定调): A1/A3 数据源切 pipeline_leads (营销管线
    正式表) — lead_judge_sync 必须先跑 (领取+服务端判真落库 status=new) —
    否则 A1/A3 无新候选 (不再直接 MCP claim)。
    """
    if dry:
        return {"ok": True, "dry": True, "note": "阶段3 判真同步+A1+A2+内容链"}
    r0 = _run("lead_judge_sync.py", ["--sample", "3"], timeout=600)
    r1 = _run("sub_selector.py", [], timeout=400)
    # A2: 找 draft 且无正文的草稿 — 交给 email_drafter 生成
    import marketing_db
    mk = marketing_db.connect()
    pending = mk.execute(
        "SELECT id FROM emails WHERE status='draft' AND (body='' OR body IS NULL)"
    ).fetchall()
    mk.close()
    r2 = {"ok": True, "n_draft": len(pending)}
    for (eid,) in pending[:10]:  # 每日上限 10 — 防 LLM 成本失控
        rr = _run("email_drafter.py", [f"--id={eid}"], timeout=120)
        if not rr["ok"]:
            r2["ok"] = False
            r2["err"] = rr["tail"]
            break
        FLOW_STATS["llm_calls"] += 1  # 营销 KPI 成本估算 (2026-08-31)
    # 内容链 (2026-09-02 审查 1.3): A3 选题 → B2 生成正文 (默认停 draft 待审批
    # — 内容审批闸 — 控制台 content_approve 发布)
    # 2026-09-03 (P3 卫生): A3 证据门槛生效 — 传 --min-evidence 5 (近 7 天判真
    # 相关候选 ≥5 才选题 — 原 C1 内调用不带参 = 默认 0 关闸 — 门槛空转)
    r3 = _run("content_planner.py", ["--min-evidence", "5"], timeout=400)
    r4 = _run("content_publisher.py", [], timeout=600)
    return {"judge_sync": r0, "select": r1, "draft": r2,
            "content_select": r3, "content_gen": r4}


def stage_4(dry: bool) -> dict:
    """执行: B1 发送 approved (配额内) + B3 跟进检测。"""
    if dry:
        return {"ok": True, "dry": True, "note": "阶段4 B1+B3"}
    r1 = _run("mail_sender.py", [], timeout=300)
    r2 = _run("followup_sender.py", ["--process", "10"], timeout=300)
    return {"send": r1, "followup": r2}


def stage_5(dry: bool) -> dict:
    """反馈: C3 轻量指标聚合 (emails/inbound/objection_kb 计数)。
    2026-09-03 (用户定稿): 并入 feedback_loop (反馈闭环聚合器 — D2 回复率/
    D4 转化/D5 文案对照组归因+调权) — 原无调度 (手动) — 现每日 stage_4
    (发送+跟进 replied 回写) 后跑 — D5 最小样本守卫防乱调。"""
    import marketing_db
    mk = marketing_db.connect()
    try:
        n_emails = mk.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        n_sent = mk.execute(
            "SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0]
        n_kb = mk.execute("SELECT COUNT(*) FROM objection_kb").fetchone()[0]
        n_kb_unsolved = mk.execute(
            "SELECT COUNT(*) FROM objection_kb WHERE solution=''").fetchone()[0]
        metric = {"emails": n_emails, "sent": n_sent, "kb": n_kb,
                  "kb_unsolved": n_kb_unsolved, "ts": time.strftime("%Y-%m-%d")}
        mk.execute(
            "INSERT INTO metrics (date, key, value, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(date, key) DO UPDATE SET value=excluded.value",
            (time.strftime("%Y-%m-%d"), "flow_daily",
             json.dumps(metric, ensure_ascii=False),
             time.strftime("%Y-%m-%d %H:%M:%S")))
        # 营销 KPI (2026-08-31 — mkt_daily — 控制台营销健康卡)
        _today = time.strftime("%Y-%m-%d")
        _wk = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
        _replied = mk.execute(
            "SELECT COUNT(*) FROM emails WHERE status='replied'").fetchone()[0]
        _draft = mk.execute(
            "SELECT COUNT(*) FROM emails WHERE status='draft'").fetchone()[0]
        _human = mk.execute(
            "SELECT COUNT(*) FROM emails WHERE status='needs_human'").fetchone()[0]
        _kb_wk = mk.execute(
            "SELECT COUNT(*) FROM objection_kb WHERE created_at >= ?",
            (_wk,)).fetchone()[0]
        _sent_today = mk.execute(
            "SELECT COUNT(*) FROM emails WHERE status='sent' AND created_at >= ?",
            (_today,)).fetchone()[0]
        mkt = {"sent_today": _sent_today, "replied_total": _replied,
               "draft": _draft, "needs_human": _human,
               "kb_new_week": _kb_wk, "llm_calls": FLOW_STATS.get("llm_calls", 0),
               "llm_cost_est": round(FLOW_STATS.get("llm_calls", 0) * 0.02, 2),
               "ts": _today}
        mk.execute(
            "INSERT INTO metrics (date, key, value, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(date, key) DO UPDATE SET value=excluded.value",
            (_today, "mkt_daily",
             json.dumps(mkt, ensure_ascii=False),
             time.strftime("%Y-%m-%d %H:%M:%S")))
        mk.commit()
    finally:
        mk.close()
    # 反馈闭环 (D2/D4/D5 — 2026-09-03 并入 — stage_4 后跑 — 见 docstring)
    fb = _run("feedback_loop.py", ["--dry-run"] if dry else [], timeout=300)
    ok = True
    if not dry and not fb["ok"]:
        ok = False
        print(f"  ⚠️ feedback_loop 失败: {fb.get('tail', [])[-1] if fb.get('tail') else ''}")
    if dry:
        return {"ok": True, "dry": True, "feedback": fb}
    return {"ok": ok, "metric": metric, "feedback": fb}


def stage_6(dry: bool) -> dict:
    """池补给守护 (2026-09-02 审计 1.6 修复): post_store 90 天 cleanup 每日
    删旧帖 (v3_scheduler daily cleanup_expired) — 若 L1 sub 不在主程序
    sub_pull 名单则只靠 expand 一次性回填 → 174k 池衰减回饿死水位。
    修复: expand_post_store 拉后 _register_sub 注册 (主程序 60s tick 接管
    每日增量拉新) — 本阶段每日保底: --register-only 确保 L1 sub 全在名单
    (防个别 sub 被 retire/pause 漏补给) + 记录 metrics pool_replenish
    (mkt_check 水位监控消费)。轻量 (~27 ensure_sub 幂等 — 无拉取成本)。"""
    if dry:
        return {"ok": True, "dry": True, "note": "阶段6 池补给守护(注册+水位)"}
    r = _run("expand_post_store.py", ["--register-only"], timeout=300)
    # 记录补给指标 — 供 mkt_check 水位监控
    import marketing_db
    mk = marketing_db.connect()
    try:
        metric = {"code": r.get("code"), "sec": r.get("sec"),
                  "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "tail": r.get("tail", [])[-1] if r.get("tail") else ""}
        mk.execute(
            "INSERT INTO metrics (date, key, value, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(date, key) DO UPDATE SET value=excluded.value",
            (time.strftime("%Y-%m-%d"), "pool_replenish",
             json.dumps(metric, ensure_ascii=False),
             time.strftime("%Y-%m-%d %H:%M:%S")))
        mk.commit()
    finally:
        mk.close()
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description="C1 主调度 (每日 06:00)")
    ap.add_argument("--stage", default="all",
                    help="3|4|5|6|all (2b 已退役 — 2026-09-02)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    # 2b mkt_scoring 退役 (2026-09-02 用户定调): 领→评→交还由 lead_judge_sync
    # 承担 (判真单点化后其 LLM 判真废弃 + 候选被 lead_judge_sync 先领空) —
    # 默认 all 不含 2b; 手动 --stage 2b 保留 (应急手动跑)
    stages = ("3", "4", "5", "6") if args.stage == "all" else (args.stage,)
    # P3 卫生 (2026-09-03): 每阶段独立 try — 原无兜底 — stage fn 内部直连 db
    # 抛异常 (marketing_db 等) 即中断整链 → 后续阶段连带跳过 (docstring 声称
    # 独立容错但 main 未实现)。失败 → 记 ok=False + 继续后续 (各阶段幂等)。
    overall_ok = True
    for s in stages:
        fn = {"2b": stage_2b, "3": stage_3, "4": stage_4,
              "5": stage_5, "6": stage_6}[s]
        try:
            r = fn(args.dry_run)
        except Exception as e:  # noqa: BLE001 — 阶段异常不阻断后续
            r = {"ok": False, "err": f"{type(e).__name__}: {str(e)[:120]}"}
        status = "✅" if r.get("ok") else "🔴"
        if not r.get("ok"):
            overall_ok = False
        print(f"{status} 阶段{s}: {json.dumps(r, ensure_ascii=False)[:200]}")
        _log(f"stage{s}", r)
    print("C1 全链 " + ("✅ 完成" if overall_ok else "🔴 有阶段失败 (见上/flow.log)"))


if __name__ == "__main__":
    main()
