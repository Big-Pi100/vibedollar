#!/usr/bin/env python3
"""mkt_check.py — 营销自动化系统巡检器 (2026-08-31)。

设计 (docs/marketing/marketing-ops-monitoring-design-20260831.md):
  每小时 15 分 cron — 10 项检查 → JSON 单行 (与 ops_check 同模式) —
  inspect.py 渲染进巡检邮件 (QQ SMTP)。

检查项:
  1 ops_server 存活       curl 127.0.0.1:8788/ops.html → 200
  2 fetch_inbound 心跳    marketing/logs/fetch_inbound.log 10min 内更新
  3 C1 flow 今日已跑      metrics flow_daily date=今日 (🔴 — 06:00 前豁免)
  4 B4 sub_operator 今日已跑  sub_operator.log 今日行 (🔴 — 06:00 前豁免)
  5 builder 本周已跑      objection_kb.log 本周成功 (🟡 — 周一 08:00 前豁免)
  6 B1 发送失败 24h       outreach_log ok=0 24h (PG) (🔴)
  7 审批积压              emails draft/needs_human 最长停留 >1 天 (🟡)
  8 营销配额              本周已发 (emails sent) vs 5 上限 (🟡 ≥4)
  9 订阅池健康            active 订阅数 + comp 余量 ≤2 (🟡)
 10 知识库增量            objection_kb 本周新增 vs 上周 (🟡 0 增长)

输出: {"mkt": {...}, "ts": ...} — 只读 (marketing.db + PG 只读 + curl)。
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta

DB = "/opt/vibedollar/marketing/marketing.db"
LOG_DIR = "/opt/vibedollar/marketing/logs"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

OUT = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "mkt": {}}


def sh(cmd: str, timeout: int = 15) -> str:
    try:
        return subprocess.run(cmd, shell=True, capture_output=True,
                              text=True, timeout=timeout).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def mkt_db():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def pg_db():
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    return db_conn()


NOW = datetime.now()
TODAY = NOW.strftime("%Y-%m-%d")
M = OUT["mkt"]

# ── 1. ops_server 存活 ────────────────────────────────
M["ops_ok"] = "200" in sh("curl -s -o /dev/null -w '%{http_code}' -m 8 http://127.0.0.1:8788/ops.html")

# ── 2. fetch_inbound 心跳 (最近 10min 有写入) ──────────
_mtime = 0.0
for _p in (os.path.join(LOG_DIR, "fetch_inbound.log"),
           "/tmp/fetch_inbound.log"):
    if os.path.exists(_p):
        _mtime = max(_mtime, os.path.getmtime(_p))
M["fetch_heartbeat"] = (time.time() - _mtime) < 600 if _mtime else False

# ── 3. C1 flow 今日已跑 (metrics flow_daily date=今日 — 06:00 前豁免)
# 2026-09-02: 初始 None (06:00 前豁免 — 00 点巡检不误报) — False 只由
# 06:00 后检查失败设置
M["flow_today"] = None
if NOW.hour >= 6:
    try:
        c = mkt_db()
        r = c.execute(
            "SELECT 1 FROM metrics WHERE key='flow_daily' AND date=?",
            (TODAY,)).fetchone()
        M["flow_today"] = bool(r)
        c.close()
    except Exception as e:  # noqa: BLE001
        M["flow_today"] = None
        M["flow_err"] = str(e)[:60]

# ── 4. B4 sub_operator 今日已跑 (log 今日行 — 06:00 前豁免)
M["b4_today"] = None
if NOW.hour >= 6:
    # 2026-09-01 修正: sub_operator 输出无日期前缀 — grep 日期永远 0 误报 —
    # 改用 mtime 判断 (今日修改 = 跑过)。logs/ 新路径优先。
    _b4_mtime = 0.0
    for _p in ("/opt/vibedollar/marketing/logs/sub_operator.log",
               "/opt/vibedollar/marketing/sub_operator.log"):
        if os.path.exists(_p):
            _b4_mtime = max(_b4_mtime, os.path.getmtime(_p))
    # launcher 触发兜底 (subprocess capture 不落 sub_operator.log)
    if _b4_mtime == 0.0 and os.path.exists(
            "/opt/vibedollar/marketing/logs/launcher.log"):
        _b4_mtime = os.path.getmtime("/opt/vibedollar/marketing/logs/launcher.log")
    M["b4_today"] = _b4_mtime > 0 and (time.time() - _b4_mtime) < 86400
    M["b4_last_run"] = time.strftime(
        "%m-%d %H:%M", time.localtime(_b4_mtime)) if _b4_mtime else "-"

# ── 5. builder 本周已跑 (周一 08:00 前豁免) ────────────
M["builder_week"] = None
_wd = NOW.weekday()  # 0=周一
if not (_wd == 0 and NOW.hour < 8):
    _log = "/opt/vibedollar/marketing/logs/objection_kb.log"  # 2026-09-01: logs/ 新路径 (旧路径不存在 — 误报)
    if os.path.exists(_log):
        _wk_start = (NOW - timedelta(days=7)).strftime("%Y-%m-%d")
        _n = sh(f"grep -c '2026-0[0-9]-[0-9]' {_log} 2>/dev/null || echo 0")
        # 简化: 文件存在且 7 天内有修改 = 本周跑过
        M["builder_week"] = (time.time() - os.path.getmtime(_log)) < 7 * 86400
    else:
        M["builder_week"] = False

# ── 6. B1 发送失败 24h (outreach_log ok=0 — PG — ts 是 text — 字符串比较
# 对齐 ops_check L447)
M["send_fail_24h"] = -1
try:
    pg = pg_db()
    _ts24 = (NOW - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    r = pg.execute(
        "SELECT COUNT(*) FROM outreach_log WHERE ok=0 AND ts >= ?",
        (_ts24,)).fetchone()
    M["send_fail_24h"] = r[0]
    pg.close()
except Exception as e:  # noqa: BLE001
    M["send_fail_24h"] = -1
    M["send_err"] = str(e)[:60]

# ── 7. 审批积压 (emails draft/needs_human 最长停留 >1 天) ─
M["backlog_n"] = 0
M["backlog_oldest_days"] = 0
try:
    c = mkt_db()
    r = c.execute(
        "SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM emails "
        "WHERE status IN ('draft','needs_human')").fetchone()
    M["backlog_n"] = r["n"] or 0
    if r["oldest"]:
        _d = datetime.strptime(str(r["oldest"])[:10], "%Y-%m-%d")
        M["backlog_oldest_days"] = (NOW - _d).days
    c.close()
except Exception as e:  # noqa: BLE001
    M["backlog_err"] = str(e)[:60]

# ── 8. 营销配额 (本周已发 emails sent vs 5 上限) ───────
M["week_sent"] = 0
try:
    c = mkt_db()
    _wk = (NOW - timedelta(days=7)).strftime("%Y-%m-%d")
    r = c.execute(
        "SELECT COUNT(*) AS n FROM emails WHERE status='sent' "
        "AND created_at >= ?", (_wk,)).fetchone()
    M["week_sent"] = r["n"] or 0
    c.close()
except Exception as e:  # noqa: BLE001
    M["week_err"] = str(e)[:60]

# ── 9. 订阅池健康 (active 订阅 + comp 余量 ≤2) ─────────
M["subs_active"] = -1
M["comp_quota_left"] = -1
try:
    pg = pg_db()
    r = pg.execute(
        "SELECT COUNT(*) FROM product_subs WHERE status='active'").fetchone()
    M["subs_active"] = r[0]
    rc = pg.execute(
        "SELECT COUNT(*) FROM product_subs WHERE status='active' "
        "AND api_key LIKE 'vibedollar_comp_%'").fetchone()
    M["comp_quota_left"] = 10 - rc[0]
    pg.close()
except Exception as e:  # noqa: BLE001
    M["subs_err"] = str(e)[:60]

# ── 10. 知识库增量 (本周新增 vs 上周) ──────────────────
M["kb_new_week"] = 0
M["kb_new_prev"] = 0
try:
    c = mkt_db()
    _wk = (NOW - timedelta(days=7)).strftime("%Y-%m-%d")
    _wk2 = (NOW - timedelta(days=14)).strftime("%Y-%m-%d")
    r = c.execute(
        "SELECT COUNT(*) AS n FROM objection_kb WHERE created_at >= ?",
        (_wk,)).fetchone()
    M["kb_new_week"] = r["n"] or 0
    r2 = c.execute(
        "SELECT COUNT(*) AS n FROM objection_kb WHERE created_at >= ? "
        "AND created_at < ?", (_wk2, _wk)).fetchone()
    M["kb_new_prev"] = r2["n"] or 0
    c.close()
except Exception as e:  # noqa: BLE001
    M["kb_err"] = str(e)[:60]

# ── 11. 案例库规模 (knowledge/cases — 启动器输入源) ──
M["casebase_n"] = -1
try:
    _kb_dir = os.path.join(ROOT, "knowledge", "cases")
    if not os.path.isdir(_kb_dir):
        _kb_dir = "/opt/vibedollar/knowledge/cases"
    M["casebase_n"] = len([f for f in os.listdir(_kb_dir)
                           if f.endswith(".yaml")]) if os.path.isdir(_kb_dir) else -1
except Exception as e:  # noqa: BLE001
    M["casebase_err"] = str(e)[:60]

# ── 12. 订阅来源统计 (自动 vs 历史 — 全链启动证据) + hot 轨道 ──
M["subs_by_track"] = {}
M["hot_subs"] = -1
try:
    pg = pg_db()
    rows = pg.execute(
        "SELECT api_key, COUNT(*) FROM product_subs WHERE status='active' "
        "GROUP BY api_key").fetchall()
    trk = {"cold": 0, "hot": 0, "comp": 0, "other": 0}
    for r in rows:
        k = str(r[0] or "")
        if "comp_" in k:
            trk["comp"] += r[1]
        elif "mkt_09" in k or "mkt_10" in k:
            trk["hot"] += r[1]
        elif "mkt_" in k or "b_line" in k:
            trk["cold"] += r[1]
        else:
            trk["other"] += r[1]
    M["subs_by_track"] = trk
    M["hot_subs"] = trk["hot"]
    pg.close()
except Exception as e:  # noqa: BLE001
    M["subs_err2"] = str(e)[:60]

# ── 13. sent 堆积 + 判分活动 (2026-09-17 重定义: "堆积" ≠ "链断") ──
# P3 (2026-09-03): 只计 active 订阅 — cancelled 订阅的 sent 残留 (早前
# mkt_scoring 时代 claim — 评分退役后永不消解) 非全链断裂证据 — 污染告警
# (105 条 cancelled 残留实证) — 残留由一次性清理处理
#
# 2026-09-17 (owner: "修那条误诊告警"): 原判据只看 **sent 绝对值 ≥50** 就断言"全链断裂"。
#   实测反证 (09-17 09:05): sent=200 里 195 条 <7 天 (正常在途窗口, 7 天到期自动 expired),
#   且 **24h 内判了 370 条** (全是 rejected) —— 链路明明是通的。真正异常的是"判了 370 条
#   却零相关 (最后一次 delivered 在 51 小时前)"，那是**判定质量**, 不是链路。
#   → 现在把"堆积量 / 24h 判分量 / 24h 相关量"三者一起取, 分类判定 (见下方 §13b 判据)。
M["sent_stuck"] = -1
M["sent_marks_24h"] = -1
M["sent_delivered_24h"] = -1
M["last_relevant_at"] = ""
try:
    pg = pg_db()
    r = pg.execute(
        "SELECT COUNT(*) FROM lead_pool lp JOIN product_subs ps "
        "ON ps.id = lp.sub_id "
        "WHERE lp.status='sent' AND ps.status='active'").fetchone()
    M["sent_stuck"] = r[0]
    # NULLIF(delivered_at,'')::timestamp —— 该列实测混有空串, 直接 ::timestamp 会报错
    r2 = pg.execute(
        "SELECT COUNT(*) FILTER (WHERE status='rejected' "
        "         AND NULLIF(delivered_at,'')::timestamp > now() - interval '24 hours'),"
        "       COUNT(*) FILTER (WHERE status='delivered' "
        "         AND NULLIF(delivered_at,'')::timestamp > now() - interval '24 hours'),"
        "       COALESCE(MAX(delivered_at) FILTER (WHERE status='delivered'),'') "
        "FROM lead_pool").fetchone()
    M["sent_marks_24h"], M["sent_delivered_24h"], M["last_relevant_at"] = r2[0], r2[1], (r2[2] or "")
    pg.close()
except Exception as e:  # noqa: BLE001
    M["sent_err2"] = str(e)[:60]

# ── 14. 全链数据节点计数 (C1 flow 今日产出验证) ──
M["chain"] = {}
try:
    c = mkt_db()
    M["chain"]["draft"] = c.execute(
        "SELECT COUNT(*) FROM emails WHERE status='draft'").fetchone()[0]
    M["chain"]["approved"] = c.execute(
        "SELECT COUNT(*) FROM emails WHERE status='approved'").fetchone()[0]
    M["chain"]["sent_emails"] = c.execute(
        "SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0]
    c.close()
except Exception as e:  # noqa: BLE001
    M["chain_err"] = str(e)[:60]

# ── 15. pricing 决策消费 (2026-09-02 审计 3.3 修复: 差异/失败零消费 —
# 纯留痕无告警 — 24h 内 competitor_pricing_check verdict=diff/fail → 告警)
M["pricing_diff_24h"] = 0
M["pricing_fail_24h"] = 0
try:
    c = mkt_db()
    _ts24 = (NOW - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    _pd = c.execute(
        "SELECT verdict, COUNT(*) AS n FROM decisions WHERE action=? "
        "AND created_at >= ? GROUP BY verdict",
        ("competitor_pricing_check", _ts24)).fetchall()
    for r in _pd:
        if r["verdict"] == "diff":
            M["pricing_diff_24h"] = r["n"]
        elif r["verdict"] == "fail":
            M["pricing_fail_24h"] = r["n"]
    c.close()
except Exception as e:  # noqa: BLE001
    M["pricing_err"] = str(e)[:60]

# ── 16. 判真同步服务心跳 (2026-09-02 阶段2: lead_judge_sync 每日落库 —
# 领取>0 但落库=0 → 异常 — judge_sync_daily metrics 消费)
M["judge_sync"] = None
try:
    c = mkt_db()
    r = c.execute(
        "SELECT value FROM metrics WHERE key='judge_sync_daily' AND date=?",
        (TODAY,)).fetchone()
    if r:
        v = json.loads(r["value"] or "{}")
        # R-2 (2026-09-02 rereview): 补 closed — 告警语义 = 闭合 (提交评分
        # 成功) 非 stored (新落库数 — 恢复日 pending 全重复 stored=0 假红)
        M["judge_sync"] = {"claimed": v.get("claimed", 0),
                           "stored": v.get("stored", 0),
                           "closed": v.get("closed", 0),
                           "err_subs": v.get("err_subs", 0)}
    c.close()
except Exception as e:  # noqa: BLE001
    M["judge_err"] = str(e)[:60]

# ── 18. 池补给守护心跳 (2026-09-02 rereview R-8: stage_6 写 pool_replenish
# 零消费 — expand 注册连败/停跑 → 174k 池静默衰减无告警 — audit 1.6 半闭环)
M["pool_replenish"] = None
try:
    c = mkt_db()
    r = c.execute(
        "SELECT value FROM metrics WHERE key='pool_replenish' AND date=?",
        (TODAY,)).fetchone()
    if r:
        v = json.loads(r["value"] or "{}")
        M["pool_replenish"] = {"code": v.get("code", -1),
                               "tail": str(v.get("tail", ""))[:80]}
    c.close()
except Exception as e:  # noqa: BLE001
    M["pool_err"] = str(e)[:60]

# ── 17. 退信统计 (2026-09-02 审计 2.3 闭环消费: fetch_inbound 识别的
# is_bounce — 24h 退信数 — 🟡 ≥1 域名信誉告警)
M["bounce_24h"] = -1
try:
    pg = pg_db()
    _ts24 = (NOW - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    r = pg.execute(
        "SELECT COUNT(*) FROM inbound_mail WHERE is_bounce=1 "
        "AND created_at >= %s", (_ts24,)).fetchone()
    M["bounce_24h"] = r[0]
    # 被退地址数 (去重 — 可达性闭环效果)
    r2 = pg.execute(
        "SELECT COUNT(DISTINCT bounce_for) FROM inbound_mail "
        "WHERE is_bounce=1 AND bounce_for != '' AND created_at >= %s",
        (_ts24,)).fetchone()
    M["bounce_addr_24h"] = r2[0]
    pg.close()
except Exception as e:  # noqa: BLE001
    M["bounce_err"] = str(e)[:60]

# ── 汇总: issues (供 inspect 🔴🟡) ─────────────────────
_issues = []
if M.get("ops_ok") is False:
    _issues.append(("🔴", "ops_server 不可达 (控制台挂)"))
if M.get("fetch_heartbeat") is False:
    _issues.append(("🔴", "fetch_inbound 心跳断 (10min 无写入)"))
if M.get("flow_today") is False:
    _issues.append(("🔴", "C1 主调度今日未跑 (06:00 后)"))
if M.get("b4_today") is False:
    _issues.append(("🔴", "B4 订阅执行器今日未跑 (06:00 后)"))
if M.get("builder_week") is False:
    _issues.append(("🟡", "builder 本周未跑 (知识库断料)"))
if isinstance(M.get("send_fail_24h"), int) and M["send_fail_24h"] > 0:
    _issues.append(("🔴", f"B1 发送失败 24h: {M['send_fail_24h']} 封"))
if M.get("backlog_oldest_days", 0) > 1:
    _issues.append(("🟡", f"审批积压: {M.get('backlog_n', 0)} 封最长 "
                    f"{M['backlog_oldest_days']} 天"))
if M.get("week_sent", 0) >= 4:
    _issues.append(("🟡", f"周配额告急: 已发 {M['week_sent']}/5"))
if isinstance(M.get("comp_quota_left"), int) and M["comp_quota_left"] <= 2:
    _issues.append(("🟡", f"comp 订阅余量 {M['comp_quota_left']}/10"))
if M.get("kb_new_week", 1) == 0 and M.get("kb_new_prev", 0) > 0:
    _issues.append(("🟡", "知识库本周零增长 (上周有增量)"))
if isinstance(M.get("hot_subs"), int) and M["hot_subs"] == 0:
    _issues.append(("🟡", "hot 内容源轨道 0 订阅 (案例库启动器未跑)"))
# 2026-09-17 重定义判据: 堆积量是"果", 判分活动才是"因"。三种情形分开:
#   ① 24h 零判分        → 判分链真的停摆 (🔴 级信号, 这里先给 🟡 + 明确措辞)
#   ② 判了但零"相关"     → 判定质量异常 (链路通, 但北极大星"交付"为 0)
#   ③ 判了也有相关       → **正常在途**, 不报警 (数字仍留在 M 里供报告明细)
_M_stack = M.get("sent_stuck")
if isinstance(_M_stack, int) and _M_stack >= 50:
    _marks, _deliv = M.get("sent_marks_24h"), M.get("sent_delivered_24h")
    if _marks == 0:
        _issues.append(("🟡", f"sent 堆积 {_M_stack} 条且 24h 零判分 — 判分链停摆"))
    elif _deliv == 0:
        _issues.append(("🟡", f"sent 堆积 {_M_stack} 条: 24h 判了 {_marks} 条但**零相关**"
                                f"(最后一条相关 {(M.get('last_relevant_at') or '?')[:16]}) "
                                f"— 判定质量异常, 链路是通的"))
    # else: 正常在途, 不报
if M.get("pricing_fail_24h", 0) > 0:
    _issues.append(("🔴", f"竞品定价核对失败 24h: {M['pricing_fail_24h']} 个 (抓取/解析)"))
elif M.get("pricing_diff_24h", 0) > 0:
    _issues.append(("🟡", f"竞品定价差异 24h: {M['pricing_diff_24h']} 个 (需人工确认)"))
_js = M.get("judge_sync") or {}
# R-2 (2026-09-02 rereview): 告警用 closed (闭合=评分提交成功) 非 stored —
# 恢复日 pending 全重复 stored=0 假红 / 失败日 stored>0 但 closed=0 假绿
if _js and NOW.hour >= 6:
    if _js.get("err_subs", 0) > 0:
        _issues.append(("🔴", f"判真同步失败订阅 {_js.get('err_subs')} 个 "
                        f"(领取 {_js.get('claimed')} — 闭合 {_js.get('closed')})"))
    elif _js.get("claimed", 0) > 0 and _js.get("closed", 0) == 0:
        _issues.append(("🔴", f"判真同步异常: 领取 {_js.get('claimed')} "
                        f"但闭合 0 (lead_judge_sync)"))
elif _js is None and NOW.hour >= 6:
    _issues.append(("🟡", "判真同步今日未跑 (lead_judge_sync — 06:00 后)"))
# R-8 (2026-09-02 rereview): pool_replenish 消费 — stage_6 补给守护心跳
_pr = M.get("pool_replenish")
if _pr is not None and NOW.hour >= 6 and _pr.get("code", 0) != 0:
    _issues.append(("🔴", f"池补给守护失败 (stage_6 — {_pr.get('tail', '')[:60]})"))
elif _pr is None and NOW.hour >= 7:
    _issues.append(("🟡", "池补给守护今日未跑 (stage_6 — 06:30 后)"))
if isinstance(M.get("bounce_24h"), int) and M["bounce_24h"] > 0:
    _issues.append(("🟡", f"退信 24h: {M['bounce_24h']} 封 ({M.get('bounce_addr_24h', 0)} 地址 — 已关停)"))
_tk = M.get("subs_by_track") or {}
if _tk.get("cold", 0) == 0 and _tk.get("hot", 0) == 0:
    _issues.append(("🔴", "敲门砖/内容源轨道全空 — 自动订阅链从未产出订阅"))

M["issues"] = _issues[:6]
M["status"] = "✅" if not _issues else "🔴" if any(
    i[0] == "🔴" for i in _issues) else "🟡"

print(json.dumps(OUT, ensure_ascii=False))
