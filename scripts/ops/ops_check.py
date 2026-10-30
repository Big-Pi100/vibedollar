#!/usr/bin/env python3
"""vibedollar 业务机检查 (部署在业务机 214.151, 运维机 SSH 调用)。

输出 JSON 单行: 全部检查结果 — 服务/调度/数据/邮件/付款/资源/成本。
用法: python3 /opt/vibedollar/ops/ops_check.py
"""
import json
import fnmatch
import os, re, sqlite3, subprocess, time, sys

DB = "/opt/vibedollar/data/mcp_store.db"
sys.path.insert(0, "/opt/vibedollar")
# 2026-09-17: 语料保留/清理的**判定口径**单独成模块 (纯函数, 可单测) ——
# 它在**本文件同目录**(业务机 /opt/vibedollar/ops/, 仓库 scripts/ops/)。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 2026-08-25 修复: 巡检数据必须查生产 PG (run_log 心跳留 SQLite — 显式连接)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
from vibedollar_v2.pipeline.db import db_conn  # PG 数据连接 (2026-08-25)
OUT = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "svc": {}, "hb": {},
       "data": {}, "mail": {}, "pay": {}, "res": {}, "cost": {}, "mcp": {},
       "site": {}, "v22": {}}

# 阶段 → 该阶段**该在更新**的轮转游标模式 (sweep_cur:<tier>:<mode> 的后缀) 与阶段标签。
STAGE_CURSOR_MODE = {4: (":posts",), 5: (":both", ":comments")}
STAGE_CURSOR_TAG = {4: "P1", 5: "P2"}
# 游标"无推进"阈值 (分钟): P1 单 sub 最坏 ~40 页 × 2.5s + 422 退避 ≈ 10 分钟 → 留足。
CURSOR_STALL_MIN = {"P1": 45, "P2": 150}

# ── scope 脏值判定 (2026-09-19 大小写漂移修复) ───────────────────────────────
# 原判据是 **精确大小写** 的 s.sub = c.display_name。DQ3 (2026-09-19) 把
#   sub_catalog.display_name 归一到真实大小写时**漏同步**了 sub_scope_llm →
#   实测 22 行"脏值"**全部**是同文本 keep 行的大小写变体 (lower()=lower() 反事实 → 0)。
#   代价不止"多报脏值", 两条路都读它:
#     · 本判据把复核过的行报成脏 (假 🔴, 会让人去"修"本来正确的数据);
#     · scripts/merge_sub_rules.py --scope 的闸门查不到 keep → 判"未复核" → **清空**
#       已落的 scope (上次只靠"先 review 后 merge"的顺序侥幸躲过)。
# 口径: 两侧都 lower() (与 merge_sub_rules 闸门的 Python 侧 _ck() **同一口径**)。
# ⚠️ 必须配表达式索引 sub_scope_llm(lower(sub), scope_text) —— 否则 NOT EXISTS 会
#   逐行退回 Seq Scan。建索引: python scripts/fix_sub_catalog_case.py --ensure-indexes
SCOPE_DIRTY_SQL = (
    "SELECT count(1) FROM sub_catalog c "
    "WHERE c.rules_json->'structured'->'scope'->>'text' IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM sub_scope_llm s "
    "  WHERE lower(s.sub) = lower(c.display_name) "
    "    AND s.scope_text = c.rules_json->'structured'->'scope'->>'text' "
    "    AND s.verdict = 'keep')")


def corpus_progress_alerts(dims_plan: int, dims_covered: int, comment_subs: int):
    """语料进度判级 (纯函数, 可单测) → (级别, 文本)。

    2026-09-17 (owner "补"): 报告要能直接回答"数据健康 + 离跑完全目录还有多远", 所以补两条:
      · **评论量纲覆盖**: 计划内 (posts_90d>=1) 的行里有多少已经有了 comments_90d。
        这是 P1-2 的评论目标能否按量纲走、B1 顺带回写有没有生效的**唯一口径**。
        计划内 >90% 未覆盖 → 🟡 (还在铺, 属信息; 真降不下来才是问题)。
      · **评论语料广度**: comment_store 覆盖了多少 sub —— 0 才是故障 (🔴)。
        其余只渲染不报警: 它就是要好多天才铺开的量 (37k sub), 天天 🟡 会让人无视告警。
    """
    dims_plan = int(dims_plan or 0)
    dims_covered = int(dims_covered or 0)
    comment_subs = int(comment_subs or 0)
    _pct = (dims_covered * 100.0 / dims_plan) if dims_plan else 0.0
    txt = ("量纲覆盖: 计划内 %s/%s (%.1f%%) | 评论语料 %s sub"
           % (dims_covered, dims_plan, _pct, comment_subs))
    if comment_subs == 0:
        return "🔴", "评论语料 0 个 sub (取货面断了?) | " + txt
    if dims_plan and _pct < 10.0:
        return "🟡", txt + " (计划内 >90% 还没量到评论量纲)"
    return "", txt


def upstream_error_level(req: int, e429: int, e422: int):
    """上游错误率判级 (纯函数, 可单测) → (级别, 文本); 级别 "" = 不报。

    窗口 = 接力日志**尾部 1 MB**(≈近几小时) —— 分子分母同窗口, 所以比值与窗口长度无关。
    阈值 (docs/fetch-throughput-efficiency-20260917.md §3.2):
      · 429 = **持久限流** (provider 快速失败 + 停批) → 真信号: ≥5 次 🟡 / ≥20 次 🔴
        (2026-09-17: 3 → 5 —— 窗口里 3 次碎 429 是噪声, 天天 🟡 会让人无视这条);
      · 422 = **瞬时限流** (provider 5s 重试兜底) → 只看比率: >1% 🟡 / >5% 🔴。
    为什么用比率: 放开采货节奏后请求数会翻倍, 只看绝对次数会把"有效率更高"误报成故障。
    """
    req, e429, e422 = int(req or 0), int(e429 or 0), int(e422 or 0)
    ratio = ((e429 + e422) / req) if req else 0.0
    txt = ("上游(接力日志尾部): 请求 %s / 429 %s / 422 %s%s"
           % (req, e429, e422, (" (%.2f%%)" % (ratio * 100)) if req else " (无请求计数)"))
    if e429 >= 20 or (req and ratio > 0.05):
        return "🔴", txt
    if e429 >= 5 or (req and ratio > 0.01):
        return "🟡", txt
    return "", txt


# ── P3 (2026-09-18) 三条巡检指标的**口径** (纯函数, 可单测) ─────────────────────
# 放在这里而不是散在采集代码里: tests/test_pool_phase_flags.py 的 U 段直接 import
# 这几个函数跑判级/逆测 (与 U1-U13 同一风格)。采集侧只负责喂数。
C2_NET_RATE_FALLBACK = 3250.0   # C2 尾巴净速率兜底 (subs/h; 实测 16 批/循环, 循环 3~5h)
C2_NET_RATE_MAX = 50000.0       # 净速率合理上限 (超了说明日志被轮转/算错 → 退回兜底)
C2_NET_MIN_SPAN_H = 1.0         # 净速率**最短**基线: 两个循环起点挨太近 = 只量到一段
C2_NET_MAX_SPAN_H = 48.0        # 净速率**最长**基线 (再老就不代表"现在"的推进了)

# ⚠️ 2026-09-18 现场实测教训: 看守**会被 systemd 反复重启** (实测 00:45/00:47/00:59 三连),
#   每次重启都会重进阶段1 并打一条「尾巴切片」头 —— 所以"最后两条头"常常只隔 0.2h:
#   实测这样算出来 1,283 sub/h (真值 ~2,700), ETA 被低估一倍多。
#   改法: 用**基线窗口内最早与最晚**两条头 (含全部阶段/重启的真实耗时 = 真·净速率),
#   并要求跨度落在 [C2_NET_MIN_SPAN_H, C2_NET_MAX_SPAN_H]。
C6_STAMP_MAX_AGE_H = 24.0       # budget_hit 戳超过这么久 = 陈旧 (接力循环 3~5h/圈)
COMMENT_ZERO_WARN_PCT = 10.0    # created_utc=0 占比告警线 (存量实测 6.6%)
# P2 (2026-09-19 owner 拍板): 评论**候选**里 bot/样板正文的占比告警线。
#   实测修前 8.2% (652/7,947 条评论候选作者 = AutoModerator; e2e 报告 P2) ——
#   5% 是"明显不对"的线, 不是"稀有"的线: 入库侧已按同一口径拦截 (comment_guard),
#   稳态应趋近 0; 一旦回升 >5% 说明拦截漏了 (新写入又在放 bot 进池)。
COMMENT_LEAD_BOT_WARN_PCT = 5.0

# 阶段2 的四种收尾 (key → 日志里那一行的特征串)。**取文中最后出现的那个** ——
#   2026-09-18 起"一遍已试完全部带"与"预算到点"**都会**落 budget_hit 戳,
#   不区分就会把"零页推进"误报成"预算不够"(处置完全不同: 查上游/换带 vs 调预算)。
#   ⚠️ 2026-09-19 (owner 批"修"): 特征串跟着看守的新措辞改了 ——
#      "一遍已试完全部 **带**" (旧 = "…全部 stale 带") / "C6 本遍结束" (旧 = "各带均已推进(6h 内)…")。
_C6_END_MARKS = (
    ("all_tried", "一遍已试完全部带"),
    ("budget", "时间预算到点提前结束"),
    ("rounds", "C6 达到轮次上限"),
    ("done", "C6 本遍结束"),
)


def c6_end_reason(text: str) -> str:
    """阶段2 **最后一次收尾**的归因 (纯函数, P3-a) → "all_tried"/"budget"/"rounds"/"done"/""。

    取文中**最后出现**的那个标记 (日志是追加的, rfind 位置最大 = 最新一条)。
    """
    best, pos = "", -1
    _t = str(text or "")
    for key, mark in _C6_END_MARKS:
        p = _t.rfind(mark)
        if p > pos:
            best, pos = key, p
    return best


# ── C6 (阶段2 分带腿) 的**共享判据** (2026-09-19, owner 批"修"两层假阳性) ─────────────
#   ① 谓词与 _tools/pool_phase_supervisor.sh 的 C6_STALE_PRED **逐字同一条**
#      (静态守卫 tests/test_c6_locked_band.py 抽两处字面量比对; 先例 = RULES_PENDING_SQL)。
#      三个 %s: last_progress_at 窗 / last_pass_done_at 窗 / 连续零页遍数 N。
#   ⚠️ 两处**必须**同时含两个时间戳 —— 这就是"第二层假阳性"的修法: 旧 ops_check 只看
#      last_progress_at, 而"已枚举到末端、last_pass_done_at 在窗内"的带会被它误报成停滞。
C6_STALE_PRED = ("COALESCE(last_progress_at, '-infinity') < now() - interval '%s hours' "
                 "AND COALESCE(last_pass_done_at, '-infinity') < now() - interval '%s hours' "
                 "AND COALESCE(no_progress_passes, 0) >= %s")
# 降级版 (看守升级前 DB 还没 no_progress_passes 列时用): **前两段逐字是 C6_STALE_PRED 的前缀**,
#   只去掉"连续遍"那一段。这样"两个时间戳"的口径在任何情况下都不漂移。
C6_STALE_PRED_TIME = ("COALESCE(last_progress_at, '-infinity') < now() - interval '%s hours' "
                      "AND COALESCE(last_pass_done_at, '-infinity') < now() - interval '%s hours'")
C6_STALE_PASSES = 2                    # 与看守 C6_STALE_PASSES 默认同值 (节奏戳才是唯一真源)
C6_STALE_WINDOW_DEFAULT_H = 24.0       # 看守没落节奏戳时的兜底 (报告里**明说**是兜底)
_C6_RHYTHM = "/opt/vibedollar/_sub_catalog_c6.rhythm"
_C6_LOCKED = "/opt/vibedollar/_sub_catalog_c6.locked"
_C6_NOROWS = "/opt/vibedollar/_sub_catalog_c6.no_new_rows"


def c6_rhythm_stale_h(text: str):
    """解析看守落的节奏戳 → (循环时长 h, 连续遍数 N, 阈值 W h); 缺/脏 → None。

    纯函数 (P3 口径: 判定不能躺在脚本里, 否则测不动)。戳格式 (看守 c6_rhythm_write):
        TS cycle_h=7.3 n=2 stale_h=7.3
    """
    _m = re.search(r"cycle_h=([0-9.]+)\s+n=(\d+)\s+stale_h=([0-9.]+)", str(text or ""))
    if not _m:
        return None
    try:
        return (float(_m.group(1)), int(_m.group(2)), float(_m.group(3)))
    except (TypeError, ValueError):
        return None


def c6_stale_sql(stale_h, npass: int) -> str:
    """填充共享谓词 (唯一填充点 —— 免得三处各写一遍 %s)。"""
    return C6_STALE_PRED % (float(stale_h), float(stale_h), int(npass))


def c6_stale_level(stale_n, total, running, npass, w_h, src="rhythm", refused_n=0):
    """(纯函数) C6 停滞判级 → (级别, 告警文案, 信息行)。

    口径与看守**同一条谓词**: 连续 npass 遍零页推进 **且** last_progress_at 与
    last_pass_done_at **都**过 w_h 窗。判级:
      · 所有分带都停滞 (且有 scan 在跑) → 🟡 "卡死";
      · 部分停滞 → 🟡 点名, 并**按 locked 戳归因** (被上游拒绝 / 未试才是轮转没喂到);
      · 0 个停滞 → 不报 (信息行仍给"阈值来自哪儿", 便于人核对判据本身)。
    src="default" → 文案**明说**用的是兜底阈值 (不假装是量出来的)。
    """
    _tot = int(total or 0)
    _n = int(stale_n or 0)
    _w = "%g" % float(w_h)
    _src = ("阈值 %sh = 由循环时长推得" % _w) if src == "rhythm" else (
        "阈值 %sh = **兜底值** (看守未落节奏戳)" % _w)
    _info = "判级: 连续 %s 遍零页推进 且 两个时间戳都过窗 (%s)" % (npass, _src)
    if _tot <= 0 or _n <= 0:
        return "", "", _info
    # 2026-09-20 (owner 报 "C6 2/8 带停滞"): **不许再无根据地说"轮转没喂到这些带"** ——
    #   实测那两个带(50-100 / 500-5k)每遍都**被喂到**(轮次 1/2), 只是上游对宽窗回
    #   422 "Timeout. Maybe slow down a bit" → 页数 0 → 被判 upstream_refused。
    #   归因要么来自 locked 戳(refused_n), 要么如实说"看接力日志的 C6 轮次行"。
    _tail = ("— 其中 %d 个带被上游拒绝 (upstream_refused: 页数 0 / 422-timeout)" % int(refused_n)
             if refused_n else
             "— 逐带原因见 _pool_phase.log 的 C6 轮次行 (0 页=上游拒绝; '未试'=轮转没喂到)")
    if running and _n >= _tot:
        return "🟡", ("C6 在跑但**所有分带**都停滞 — 连续 %s 遍零页推进 且 两个时间戳都 >%sh %s"
                      % (npass, _w, _tail)), _info
    return "🟡", ("%d/%d 个分带停滞 (连续 %s 遍零页推进 且 两个时间戳都 >%sh) %s"
                  % (_n, _tot, npass, _w, _tail)), _info


def c6_leg_age_level(cycle_h, age_h, running):
    """(纯函数) "阶段2 整条腿多久**没开跑**" → (级别, 文案)。级别 "" = 不报。

    ⚠️ 入参 age_h = **阶段2 上次开跑距今**(节奏戳龄), **不是**"分带里最旧的 last_progress_at"
    —— 后者会把"某一带卡在带末/被上游拒绝"误当成"整条腿停摆"(2026-09-19 实测踩到:
    10k-50k 的 last_progress_at 是 24.9h 前, 于是刚上线的第一版在这里又亮了一枚假 🟡)。
    为什么需要**第二条**判据: "连续 N 遍零页推进"只在**被喂到时**才计数 —— 若接力卡在别的
    阶段 (阶段2 一次都轮不上), 计数不会涨, 只靠它会把"整条腿停摆"判成健康
    (2026-09-13 那次"游标冻结 2 天没人知道"正是这一类)。
    阈值 = max(2×循环时长, 36h): 一个正常循环可以到 ~20h (P2 24 轮 + C2 尾巴), 所以地板取
    36h —— 既不与正常长循环打架, 又比"2 天没人知道"那次快得多。阈值在报告里显示。
    缺节奏戳 (age_h=None) → 不报 (判据未生效由"兜底阈值"信息行 + streak_col 降级告警承担)。
    """
    if age_h is None:
        return "", ""
    _lim = max(2.0 * float(cycle_h or 0), 36.0)
    if float(age_h) <= _lim:
        return "", ""
    _txt = ("阶段2 (C6) 已 %sh 没被喂到任何带 (> max(2×循环 %sh, 36h) = %gh)"
            % (round(float(age_h), 1), ("%g" % float(cycle_h)) if cycle_h else "?", _lim))
    if running:
        _txt += " — 且此刻有 --scan 进程在跑却零推进"
    else:
        _txt += " — 接力可能卡在别的阶段 (阶段2 一直没轮到)"
    return "🟡", _txt


def c6_stamp_level(stale_bands, reason: str, age_h, refused_n=0, no_rows_n=0, npass=None):
    """阶段2 budget_hit 戳的判级 (纯函数, P3-a) → (级别, 文本); 级别 "" = 不报。

    口径 (owner 要求"文案要能归因"):
      · 戳**不存在** = 阶段2 正常完成 (调用方不调用本函数);
      · stamp 里 stale_bands > 0 → 🟡, 且**必须区分**收尾原因:
          - "budget"    = 时间预算到点 (调预算/看日志)
          - "all_tried" = 一遍喂完全部带, 仍有带**连续 N 遍零页推进** (预算再大也没用)
        reason="rounds" (轮次上限) 与未知 (日志被轮转) 也各给独立文案;
      · stale_bands == 0 → 不报; 戳龄 >= C6_STAMP_MAX_AGE_H → 不报 (陈旧)。
    ⚠️ 2026-09-19 (owner 批"修"): all_tried **不许**再断言"上游 422 锁死" ——
      实测那 6 个"零推进"带里 4 个其实页在推进 (只是 upsert 幂等没有新行), 只有
      locked 戳里 reason=upstream_refused 的带才配这句 (refused_n 由调用方从 locked 戳数出来)。
    """
    n = int(stale_bands or 0)
    if n <= 0:
        return "", "阶段2 上次收尾时无停滞带"
    _age = "时刻未知" if age_h is None else ("%.1fh 前" % float(age_h))
    if age_h is not None and float(age_h) >= C6_STAMP_MAX_AGE_H:
        return "", ("阶段2 上次非正常收尾的戳已 %s (> %.0fh) — 陈旧, 不报"
                    % (_age, C6_STAMP_MAX_AGE_H))
    _np = ("连续 %s 遍" % npass) if npass else "连续多遍"
    if reason == "all_tried":
        _t = ("阶段2 一遍已试完全部带, 仍有 %d 个带 %s**零页推进** (判据: 连续遍账本 + "
              "last_progress_at 与 last_pass_done_at 都过窗) — **不是**预算不够 "
              "(调 C6_MAX_SECONDS 无用)" % (n, _np))
        if refused_n:
            _t += "; 其中 %d 个带被上游拒绝 (upstream_refused, 页数==0)" % int(refused_n)
        else:
            _t += "; 本遍**没有** upstream_refused 的带 (零页另有原因, 见接力日志)"
        return "🟡", _t + (" — 上次 %s" % _age)
    if reason == "budget":
        return "🟡", ("阶段2 因**时间预算到点**提前结束(非完成) — 上次 %s; "
                      "仍有 %d 个带 %s零页推进" % (_age, n, _np))
    if reason == "rounds":
        return "🟡", ("阶段2 达到**轮次上限**收手(非完成) — 上次 %s; %d 个带 %s零页推进"
                      % (_age, n, _np))
    return "🟡", ("阶段2 上次非正常收尾 (**日志里找不到归因** —— 可能被轮转掉了) — "
                  "上次 %s; %d 个带 %s零页推进" % (_age, n, _np))


# 阶段6 (rules 补齐腿, 2026-09-18 owner) 的判据常量。
#   48h: 接力一个循环 3~5h, 阶段6 **每个循环都跑** → 抓取→结构化的落差正常 < 6h;
#   超 48h = 配对腿(分析/合并)真的没跟上(不是抖动)。
RULES_LAG_WARN_H = 48.0
RULES_STAMP_MAX_AGE_H = 24.0      # 与 C6 同一口径: 戳太老 = 上一轮的历史, 不刷屏


def rules_leg_level(pending, struct_pending, lag_h, stamp_age_h=None, stamp_left=None,
                    scope_dirty=None) -> tuple:
    """阶段6 (rules 补齐腿) 的判级 (纯函数) → (级别, 文本); 级别 "" = 不报。

    四条口径 (owner 2026-09-18 "rules 是触达不可或缺的数据"):
      ① **结构化落后取货** > RULES_LAG_WARN_H(48h) → 🟡
         判据 = max(rules_fetched_at) vs max(rules_analyzed_at)。
         ⚠️ 这里的"取货"= 抓取腿/枚举器最后一次写 rules_fetched_at 的时刻。
         rules_fetched_at **不是**"有没有拉过 rules"的判据(那是 rules_json IS NULL, 见
         scripts/fetch_sub_rules.py 的 PENDING_SQL) —— 它只做**新鲜度**用。
      ② budget_hit 戳存在 + 未陈旧(< 24h) + 待补 > 0 → 🟡 (预算到点 = 截断, 必须可见)
      ③ **scope 脏值残留** > 0 → 🟡 (2026-09-18 任务A 的 fail-closed 闸门):
         落了 scope.text 但复核表 sub_scope_llm 里**没有**对应的 keep 判定。
         为什么必须报: 闸门是"没 keep 就不落", 而"复核表被清 / 复核腿没跑 / merge 走了老代码"
         这三种情况都**不会报错** —— 只会静默留下读不出来的话题范围 (实测 11% 那一批),
         所以只有计数能看见。scope_dirty=None(读不到表)不报, 不编数字。
      ④ 其余 → 不报 (返回"")。
    """
    out = []
    if lag_h is not None and float(lag_h) > RULES_LAG_WARN_H:
        out.append("结构化落后取货 %.0fh (> %.0fh) — 配对腿(分析/合并)没跟上"
                   % (float(lag_h), RULES_LAG_WARN_H))
    if (stamp_age_h is not None and float(stamp_age_h) < RULES_STAMP_MAX_AGE_H
            and int(stamp_left or 0) > 0):
        out.append("上次因**预算到点提前结束(非完成)** — 剩 %d 行待补, %.1fh 前"
                   % (int(stamp_left), float(stamp_age_h)))
    if scope_dirty is not None and int(scope_dirty) > 0:
        out.append("scope 脏值残留 %d 行 (落了 scope.text 但复核表里没有 keep 判定)"
                   " — 跑 llm_review_sub_rules.py --scope-review 后 merge_sub_rules --scope 清理"
                   % int(scope_dirty))
    if not out:
        return "", ""
    return "🟡", "；".join(out)


def comment_created_zero_level(zero_n, total_n) -> tuple:
    """comment_store.created_utc=0 的**占比**判级 (纯函数, P3-b) → (级别, 文本)。

    为什么单独看这个 (P2 之后读路径已经统一兜底了): 兜底只让**判定**不算错,
    存量 0 本身仍是数据质量问题 —— 回填是**被动**发生的 (只随取货命中这些行),
    占比降不下去 = 取货面没覆盖到它们, 或 upsert 又在丢时间。
    阈值 10%: 存量实测 6.6% (33,270/504,501) 属已知且正在被动收敛 → 常态就是 6~7%,
    设 5% 会天天 🟡; >10% 才说明"不止存量" (新写入也在丢) 或回填完全没生效。
    """
    z, t = int(zero_n or 0), int(total_n or 0)
    if t <= 0:
        return "", "comment_store 无数据 (不判占比)"
    pct = z * 100.0 / t
    txt = ("评论 created_utc=0 占比 %.2f%% (%d/%d; P2 回填被动收敛中)"
           % (pct, z, t))
    if pct > COMMENT_ZERO_WARN_PCT:
        return "🟡", txt + (" — 超过 %.0f%%: 存量之外**可能新写入也在丢时间**"
                            "(查 upsert_comments) 或回填没生效" % COMMENT_ZERO_WARN_PCT)
    return "", txt


def comment_lead_bot_level(bot_n, total_n) -> tuple:
    """评论**候选**里 bot/样板正文占比的判级 (纯函数, P2) -> (级别, 文本); 级别 "" = 不报。

    分子 = 作者在 comment_guard.BOT_AUTHORS 或正文命中 BOT_BODY_SIGNATURES 的
      **可交付**评论候选 (已标记不可交付的存量行**不计入**分子分母 —— 它们已经
      被挡在候选之外, 再算进来会让占比永远降不下去, 指标就失去意义)。
    分母 = 全部可交付评论候选 (lead_pool.kw_type='comment' 且未被标记)。
    阈值 5%: 实测修前 8.2% (652/7,947) → 🟡; 入库拦截后稳态应趋近 0,
      回升即说明"新写入又在放 bot 进池"(与 comment_store 指纹表同源判定)。
    """
    b, t = int(bot_n or 0), int(total_n or 0)
    if t <= 0:
        return "", "评论候选 0 条 (无数据, 不判占比)"
    pct = b * 100.0 / t
    txt = "评论候选 bot/样板占比 %.2f%% (%d/%d)" % (pct, b, t)
    if pct > COMMENT_LEAD_BOT_WARN_PCT:
        return "🟡", txt + (" — 超过 %.0f%%: 入库侧拦截可能漏了"
                            "(查 pipeline/comment_guard 的 BOT_AUTHORS / "
                            "BOT_BODY_SIGNATURES)" % COMMENT_LEAD_BOT_WARN_PCT)
    return "", txt


def comment_lead_bot_predicate() -> tuple:
    """(SQL 谓词, 参数) —— bot/样板判定**从 comment_guard 常量表生成**。

    刻意不在这里手写第二份指纹: 入库拦截 (写侧) 与巡检 (读侧) 必须同源,
    否则"拦截口径"和"指标口径"会各走各的 (本仓库反复踩过的漂移)。
    """
    from vibedollar_v2.pipeline import comment_guard as _cg
    _authors = sorted(_cg.BOT_AUTHORS)
    _sigs = list(_cg.BOT_BODY_SIGNATURES)
    pred = ("lower(btrim(cs.author)) IN (" + ",".join(["%s"] * len(_authors)) + ")"
            + (" OR " if _sigs else "")
            + " OR ".join(["cs.body ILIKE %s"] * len(_sigs)))
    args = list(_authors) + ["%" + s + "%" for s in _sigs]
    return pred, args


def c2_net_rate(cycles, fallback: float = C2_NET_RATE_FALLBACK) -> dict:
    """C2 尾巴的**净推进速率** (subs/h, 纯函数, P3-c)。

    cycles = [(epoch_seconds, 全表待补行数), ...] —— 接力日志里每个循环起点的那条
    「阶段1 尾巴切片: 全表待补 N」; 按时间升序 (只取最后两个)。
    为什么要**净**速率: 旧口径用"近 1 小时体检行数"算 ETA = C2 **连续在跑**时的瞬时
    速率; 而接力是 C2→C6→C2'→P1→P2 循环, C2 只占其中一段 → 瞬时速率把 ETA
    **低估约 2 倍** (实测: 16 批/循环、循环 3~5h、净 ~3,200-3,300 subs/h)。
    返回 {"rate", "basis": "log"|"default", "span_h", "delta", "points"}。
    ⚠️ 取**基线窗口内最早与最晚**两条 (不是最后两条) —— 见上面 C2_NET_MIN_SPAN_H 的现场
       教训: 看守被 systemd 反复重启时, 最后两条头可能只隔 0.2h → 速率失真一倍多。
    """
    _c = [c for c in (cycles or []) if c and len(c) >= 2]
    _c = sorted(_c)
    if len(_c) >= 2:
        try:
            _dt_h = (float(_c[-1][0]) - float(_c[0][0])) / 3600.0
            _delta = int(_c[0][1]) - int(_c[-1][1])     # 待补**减少**量 = 净推进
        except Exception:  # noqa: BLE001 — 脏数据 → 兜底
            _dt_h, _delta = 0.0, 0
        if C2_NET_MIN_SPAN_H <= _dt_h <= C2_NET_MAX_SPAN_H and _delta > 0:
            _rate = _delta / _dt_h
            if _rate <= C2_NET_RATE_MAX:
                return {"rate": int(round(_rate)), "basis": "log",
                        "span_h": round(_dt_h, 2), "delta": _delta,
                        "points": len(_c)}
    return {"rate": int(round(fallback)), "basis": "default",
            "span_h": None, "delta": 0, "points": len(_c)}


def c2_eta_days(pending, net_rate) -> float | None:
    """按**净速率**算 C2 尾巴 ETA (天, 纯函数, P3-c) = 待补 ÷ 净速率(subs/h) ÷ 24。"""
    p, r = int(pending or 0), float(net_rate or 0)
    if p <= 0:
        return 0.0
    if r <= 0:
        return None
    return round(p / r / 24.0, 1)


def sweep_cursor_stall(cursors: dict, stage: int, tag: str) -> str:
    """轮转游标"多久没有任何 sub 完成"告警 (纯函数, 便于逆测)。返回 "" 表示无告警。

    ⚠️ **只判当前阶段对应模式的那条游标** (2026-09-17 修):
      P2 从 `sweep_cur:hot:both` 改成 `sweep_cur:all:both` (owner: "P2按全目录口径的计划")
      之后, 旧键**永远不再更新** —— 若对**所有**游标施加阈值, 报告会长期误报
      "轮转游标 hot:both 已 N 分钟无任何 sub 完成" (实测会被这条假 🔴 每小时发一封邮件)。
      与下面的"配置漂移守卫"同一条原则: 按当前阶段的模式判, 不看其余历史游标。
    """
    _st = int(stage or 0)
    want = STAGE_CURSOR_MODE.get(_st, ())
    cap = CURSOR_STALL_MIN.get(str(tag or ""), 0)
    # 阶段标签必须与阶段自洽 (调用方 _tag 就是这么推出的) —— 不自洽宁可不判, 免得误报。
    if not want or not cap or STAGE_CURSOR_TAG.get(_st) != str(tag or ""):
        return ""
    # ⚠️ 同一模式可能有多条**历史**游标 (P2 从 hot 改成 all 后 `hot:both` 就永远不动了),
    #    所以只认**最新那条** (at_age_min 最小): 拿最旧的判会长期误报。
    _cand = []
    for _k, _cv in sorted((cursors or {}).items()):
        if not any(str(_k).endswith(_w) for _w in want):
            continue
        try:
            _age = int((_cv or {}).get("at_age_min", -1))
        except Exception:  # noqa: BLE001
            _age = -1
        if _age >= 0:
            _cand.append((_age, str(_k)))
    if not _cand:
        return ""
    _age, _key = min(_cand)
    if _age > cap:
        return (f"轮转游标 {_key} 已 {_age} 分钟**无任何 sub 完成**"
                f" (阈值 {cap} 分钟)")
    return ""


# ── §15 反向漂移 (线上有 / 仓库无) 的**白名单 + 判定口径** (2026-09-19 owner 定调) ──
# 为什么需要: 正向比对 (仓库→线上, deploy_python.py --check-only) **看不见"线上
# 多出来的文件"** —— 实测业务机上躺着三个从未入库的 provider 文件 (anysearch /
# kevsosmooth / prowlo)。线上跑的是没进版本库的代码, 这类漂移能长期潜伏: 没人比对、
# 没人知道, 而回滚时按仓库旧版覆盖就把线上真身弄丢 (2026-09-13
# _pool_phase_supervisor.sh 就是这么丢掉 C6/C2' 两个阶段的)。
#
# 期望集来自 `scripts/systemd-scripts.json` 的 `expect` 段 (由
# scripts/check_systemd_scripts.py --update 从**仓库**生成, 范围与路径映射复用
# deploy_python.py 的单一真源) → 线上有 / 仓库无 / 不在白名单 = 🟡。
#
# 白名单**显式**: 每条都写清"为什么它允许不在仓库里", 免得下次有人以为漏了。
# 白名单只决定"报不报", 不决定"看不见" —— 报告里仍渲染白名单条数。
REVERSE_ALLOW_GLOBS = (
    ("*.pyc", "Python 字节码 (由 .py 生成, 不入库)"),
    ("__pycache__/*", "字节码目录 (解释器自建)"),
    # 2026-09-21: `*.bak` / `*.bak_*` **移出白名单**。本反向漂移扫描只覆盖
    #   `_rd_dirs` = vibedollar_v2 / scripts / ops —— `backup/` 根本不在扫描范围,
    #   所以这两条白名单**唯一**的作用就是把"代码树里散落的备份"藏起来。实测业务机
    #   这三个目录下躺了 **158 个 (11 MB)** 散落 .bak (09-07~09-13), 长期无人看见
    #   (owner 2026-09-21 已清)。收紧了它们才会正常报 🟡。
    #   deploy_python.py 的 backup/deploy_* 是同族但不在扫描面 → 不需要白名单。
    ("*.orig", "合并残留"),
    ("*.rej", "补丁拒绝残留"),
    ("*.log", "运行日志"),
    ("*.out", "运行输出"),
    ("*.err", "运行错误输出"),
    ("*.lock", "运行锁"),
    ("*.locked", "运行锁 (接力独占锁)"),
    ("*.cursor", "接力游标状态"),
    ("*.stamp", "接力打点"),
    ("*.budget_hit", "接力预算戳"),
    ("*.good", "运行状态戳 (_fetch_rate.good 之类)"),
    # 2026-09-21: `_fetch_rate.step` 是取货节奏阶梯的**档位下标**(pool_phase_supervisor.sh
    #   写), 属于正常运行时状态; 原白名单只有 *.good → 它一直以 🟡 反向漂移出现。
    #   长期挂黄 = 大家学会忽略黄色 (与 _ROOT_LEGACY 同款教训), 所以显式放过。
    ("*.step", "运行状态戳 (_fetch_rate.step = 取货节奏档位下标)"),
    ("_sub_*", "接力状态/stamp/lock (根目录)"),
    (".env", "业务机密钥/环境 (绝不入库)"),
    (".env.*", "业务机密钥/环境 (绝不入库)"),
    ("vibedollar_v2/data/*", "历史 SQLite 测试库 (已迁 PG; 留着是本地测试用)"),
    ("backup/*", "部署备份 (回滚能力, 不入库)"),
    ("logs/*", "运行日志"),
)
# ⚠️ 下面这些是**代码**文件被登记成白名单 —— 共同点 = "零引用 + 仓库里已有取代者,
#    或已按 efc0717 归档"。判定依据逐条写在值里 (引用证据见本轮巡检报告)。
#    纪律: 若哪天有人把它们重新用起来, 应当**收进仓库**而不是继续躺在白名单
#    (进了白名单, 反向检查就再也不会为它们报 🟡)。
REVERSE_ALLOW_EXACT = {
    "vibedollar_v2/=|keep":
        "grep 输出误落盘 (2026-09-04, 536B) —— 历史垃圾; owner 口径: 不删只登记",
    "launch_em.sh":
        "业务机手动启动脚本 (案例库 email_enrich; §12 根目录白名单同类) —— 全树零自动引用",
    "launch_ss.sh":
        "业务机手动启动脚本 (案例库 starterstory; §12 根目录白名单同类) —— 全树零自动引用",
    "scripts/ops_check.py":
        "ops_check 的**陈旧副本** (2026-08-27, 24KB; 真身是 ops/ops_check.py 130KB) —— 零引用, "
        "但留在线上会让人跑错版本 (README 记过同类事故)",
    "scripts/ops_check_fi.py":
        "收件轮询一次性前身 (R35 2026-08-27) —— 已被 scripts/ops/fetch_inbound.py + cron 取代",
    "scripts/backfill_categories.py":
        "案例 category 一次性回填 (2026-08-13, 自述\"一次性\") —— 零引用",
    "scripts/gen_queue.py":
        "营销队列生成器 v2 (2026-08-30) —— 零引用 (现役 = scripts/marketing_flow.py + sub_operator.py)",
    "scripts/gen_emails_by_sub.py":
        "邮箱-订阅关联一次性修复 (email-sub-linkage-fix) —— 零引用",
    "scripts/expand_sub_pool_v4.py":
        "扩池 v4 一次性脚本 (2026-08-25) —— 零引用 (现役 = scripts/expand_sub_pool.py)",
    "scripts/vps_collect.sh":
        "旧每日采集入口 (v2.8.2) —— 零引用 (现役 = 接力看守 + 各 cron 腿)",
    "scripts/industry/mp_r16.py":
        "P3 产品→行业映射一次性分类 (2026-08-25, 自述逻辑已并入订阅流程) —— 零引用",
    "vibedollar_v2/pipeline/ps_r13.py":
        "post_store 仓库层 v13 中间版本 —— 被 v13b/现行 post_store 取代, 零引用",
    "vibedollar_v2/pipeline/ps_r13b.py":
        "post_store 仓库层 v13b 中间版本 —— 同上, 零引用",
    "vibedollar_v2/pipeline/monitor.py":
        "v2 keyword monitor 池 —— 仓库已于 efc0717 归档 (sub_pull 仅注释对齐), 零运行时 import",
    "vibedollar_v2/pipeline/word_cleaner.py":
        "V3 词表清洗 —— 仓库已于 efc0717 归档 (零引用)",
    "vibedollar_v2/pipeline/mtr.py":
        "v2 指标采集 —— 零引用 (指标面已由巡检接管)",
    "vibedollar_v2/pipeline/migrate_sqlite_to_pg.py":
        "SQLite→PG 迁移一次性脚本 (2026-08-24, 迁移已完成) —— 零引用",
}


def reverse_drift_allowed(rel: str):
    """(纯函数) 线上相对路径是否允许"仓库没有" → 返回原因; \"\" = 不在白名单 (要报警)。"""
    if rel in REVERSE_ALLOW_EXACT:
        return REVERSE_ALLOW_EXACT[rel]
    for _pat, _why in REVERSE_ALLOW_GLOBS:
        if fnmatch.fnmatch(rel, _pat) or fnmatch.fnmatch("/" + rel, _pat):
            return _why
    return ""


def reverse_drift_judge(live_paths, expect_files, limit: int = 8):
    """(纯函数) 反向漂移判定 → dict。

    live_paths   = 线上**实际存在**的相对路径 (采集侧 os.walk 得到, 已剪掉 __pycache__)
    expect_files = 仓库侧"业务机该有"的 live 相对路径 (清单 expect.files)
    返回 {"extra": 前 limit 条野文件, "extra_n": 总数, "allowed_n": 白名单命中数,
          "scanned": 扫描数}。
    ⚠️ 只按**路径**判 (不比内容): "线上有/仓库无"本身就是漂移信号 —— 内容比对是
        §13 (正向) 的职责, 两者互补。
    """
    _exp = set(expect_files or ())
    _extra, _allowed = [], 0
    for _p in sorted(set(live_paths or ())):
        if _p in _exp:
            continue
        if reverse_drift_allowed(_p):
            _allowed += 1
        else:
            _extra.append(_p)
    return {"extra": _extra[:limit], "extra_n": len(_extra),
            "allowed_n": _allowed, "scanned": len(set(live_paths or ()))}


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""


# ── comment_store 去重子版块数 —— **进程内只算一次** (2026-10-15) ────────────────
# 背景: `COUNT(DISTINCT lower(sub)) FROM comment_store` 是 comment_store **全表扫描**,
#   且 `lower()` 包住列 → 索引失效。2026-10-15 实测 **59.3s/次**
#   (见 docs/ops-check-240s-超时排查-2026-10-15.md; 作者 §3.42 记的 32.3s 已随数据量翻倍)。
#   ⚠️ 而它在 **§11 (C2 进度)** 与 **§14 (库存)** 各算了一遍 → 白花 ~59s/轮。
# 现在: 两处共用**同一次**结果。附带好处: 消除两段之间的**数据漂移** —— 原来是两次独立
#   快照, 数据在动时 §11 与 §14 报的 comment_subs 可能差几行。
# ⚠️ 口径**保持精确**: 不用 pg_stats.n_distinct 估算 (它**大小写敏感**, 12,736 vs 精确
#   35,494) —— 换口径比慢更糟, 这是作者 §3.42 已试过并否决的路。
#
# ── 2026-10-15 (第二步): 改用**松散索引扫描** (loose index scan) ────────────────
# 原写法 `SELECT COUNT(DISTINCT lower(sub)) FROM comment_store` 的实测 (20,093,484 行):
#   `Seq Scan 31.3s (read=1,268,439 块) → Sort (work_mem=4MB → **外部归并落盘 652MB**)`
#   → 合计 **77.3s** (作者 §3.42 记的 32.3s 已随数据量涨到 2~3 倍)。
# `enable_seqscan=off` 也没救 (72.4s —— 计划变成 Index Scan, 1.69M 块读 ≈ 整个堆, 不是 index-only)。
# 新写法的原理: `idx_comment_sub_lower (lower(sub), fetched_at)` 已按 lower(sub) 有序,
#   于是"递归地取下一个更大的值"只需 **distinct 数** 次索引探针, 而不是扫 2009 万行。
# 实测 (2026-10-15, 同一时刻对照, 同一次会话):
#   松散扫描 **16.4s → 57460**   |   COUNT(DISTINCT) **58.6–77.3s → 57460** (逐字相同)
#   → **口径完全不变**, 且**按 distinct 数伸缩**: 行数再涨也不会变慢。
# 上界: 递归次数 = comment_store 里的 distinct sub 数 (当前 57,460; 受目录 sub 总数 ~141k 约束)。
_C_COMMENT_SUBS = None
_COMMENT_SUBS_SQL = (
    "WITH RECURSIVE lo(v) AS ("
    "  SELECT min(lower(sub)) FROM comment_store"
    "  UNION ALL"
    "  SELECT (SELECT min(lower(sub)) FROM comment_store WHERE lower(sub) > lo.v)"
    "    FROM lo WHERE lo.v IS NOT NULL"
    ") SELECT count(*) FROM lo WHERE v IS NOT NULL")


def comment_subs_exact(conn) -> int:
    """distinct sub 数 (松散索引扫描) —— 首次调用真查, 之后走进程内缓存。"""
    global _C_COMMENT_SUBS
    if _C_COMMENT_SUBS is None:
        _C_COMMENT_SUBS = int(conn.execute(_COMMENT_SUBS_SQL).fetchone()[0] or 0)
    return int(_C_COMMENT_SUBS)


# 1. 服务
for s in ["mcp-server", "v3-backend", "cloudflared", "vibedollar-creem",
          "pool-phase",
          # 2026-09-15: 补齐 7/7 —— 这两个也是生产服务, 原先不在检查名单内
          # (internal_api 是**支付入账链上游** /internal/set_tier|add_credit,
          #  ops-server 是运维控制台)。漏检 = 挂了没人知道。
          "internal_api", "ops-server"]:   # 2026-09-12: 接力看守 (C2→C6→C2'→P1→P2) 纳入服务检查
    # R21b (2026-08-26): 恢复字符串格式 — dict 结构导致 LLM 消费端
    # (stream-deepseek 报告渲染) 误把 active 标 🔴 (结构变化未适配)
    _st = (sh(f"systemctl is-active {s}") or "unknown").strip()
    OUT["svc"][s] = "active" if _st == "active" else f"INACTIVE({_st})"

# 2. 调度心跳 (2026-08-25 修复: run_log 实际迁 PG — 切 PG 后 daemon 写
# PG run_log — 查 SQLite 旧库导致心跳永远显示停摆)
try:
    c = db_conn()
    # 2026-09-08 (巡检改进): pull 每轮 (~60s) 无条件写 (pulled=0 也写) —
    # 调度主心跳; pull_sub 仅拉到 sub 才写 (无到期/24h 周期 sub 时合法静默
    # 数小时 — 旧判据按 pull_sub age 一刀切必误报)。inspect 侧据此改判:
    # pull 停摆 🔴; pull_sub 仅在"有到期 sub 且无明细"时判停滞。
    # 2026-09-09 (C-2): 词搜腿退役 — 心跳预期移除 words (事件不再产生,
    # 保留则恒 🔴"无记录"误报)。
    # 2026-09-24: 新增 tick —— v3-backend 的**独立守护线程**每 60s 写, 与"这一轮在干什么"
    #   无关 (见 v3_scheduler._heartbeat_tick)。预期间隔 60s, 容忍 5 分钟。
    # 2026-10-30 (owner 批"1、2、3都做"): pipeline/guard 的间隔是**自适应**的 ——
    #   基础 PIPELINE_INTERVAL=1800, 负载 loadavg>2.5 时 ×2 延长, 封顶
    #   PIPELINE_INTERVAL_MAX=7200 (见 v3_scheduler.py L104-105)。
    #   旧值 2700(45min) **比封顶还短** ⇒ 只要负载触发延长就必报 🟡。
    #   实测 10-30: 从 09:42 起连续 5 轮都是 120min 间隔 (17:44/15:43/13:43/11:42/09:42),
    #   每轮都被这条判据打成"超 60min 未跑" —— 纯误报, 还掩盖了真正的停摆。
    #   现取 8100 = 7200 封顶 + 900 容忍 (相当于放宽到 2h15m)。
    #   ⚠️ guard 与 pipeline 在 v3_scheduler 的**同一个 if 块内**, 必然同频, 同步放宽。
    _EXPECT = {"tick": 300, "pull": 600, "pull_sub": 900,
               "pipeline": 8100, "guard": 8100, "daily": 93600}  # 预期间隔秒
    # (pull_sub 批量自适应周期可达 ~15min; 其余 1.5× 常规周期)
    _now_epoch = time.time()
    _now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    for e in ("tick", "pull", "pull_sub", "pipeline", "guard", "daily"):
        r = c.execute(
            "SELECT ts, ok, substr(detail,1,80) FROM run_log WHERE event=? ORDER BY id DESC LIMIT 1",
            (e,)).fetchone()
        if r:
            age = max(0, int(_now_epoch - time.mktime(time.strptime(r[0], "%Y-%m-%d %H:%M:%S"))))
            # R21 (2026-08-26): 自动判定 — age 超预期间隔 → ⚠️ (数据仍到但停摆风险)
            st = "✅" if age <= _EXPECT.get(e, 3600) else "⚠️"
            OUT["hb"][e] = {"ts": r[0], "ok": r[1], "detail": r[2] or "",
                            "age_s": age, "status": st}
        else:
            OUT["hb"][e] = {"status": "🔴", "detail": "无记录"}
        # 2026-09-08 (巡检改进): pull_sub 附到期 active sub 数 (口径对齐
        # sub_pull.tick_once: sub_monitor active + last_pull_at 空/已到期) —
        # inspect 据此区分合法静默 (due_n=0 → 不告警) 与真摄入停滞
        # (due_n>0 且无明细 → 🔴; 09-07 dirty last_post_ids 实证: due 1232
        # 但 pulled=0 errors=40 → pull_sub 静默 9h 被旧判据掩盖)。
        if e == "pull_sub":
            try:
                due_n = c.execute(
                    "SELECT COUNT(*) FROM sub_pull_state s JOIN sub_monitor m "
                    "ON m.sub=s.sub AND m.status='active' "
                    "WHERE s.last_pull_at='' OR s.last_pull_at <= ?",
                    (_now_str,)).fetchone()[0]
            except Exception:  # noqa: BLE001 — 表缺失/读失败 → -1 (inspect 显式降级)
                due_n = -1
            OUT["hb"][e]["due_n"] = due_n
    # 3. 数据
    for k, sql in [
        ("lead_new", "SELECT COUNT(*) FROM lead_pool WHERE status='new'"),
        # 2026-08-30: sent 只统计活跃订阅 (退订订阅的 sent 残留不可评 —
        # 已退订重建多次产生误报 — R21 判定失真)
        ("lead_sent", "SELECT COUNT(*) FROM lead_pool lp JOIN product_subs ps "
                      "ON ps.id=lp.sub_id WHERE lp.status='sent' "
                      "AND ps.status='active'"),
        ("lead_delivered", "SELECT COUNT(*) FROM lead_pool WHERE status='delivered'"),
        # 2026-09-24 (§3.42): 原样是 COUNT(*) —— 6,072,963 行实测 **33.1s**, 而本段 240s 预算
        #   被这类"写于几十万行时代"的聚合吃满 (巡检因此整段变红)。改成 **reltuples 估算**
        #   (`post_store_est=1` 标注在回执里, 报告显示 "≈")。精确值另有出处: 清理腿自己记账。
        ("post_store", "SELECT reltuples::bigint FROM pg_class WHERE relname='post_store'"),
        # 2026-09-09 (C-2): word_queue 数据项移除 — 词搜腿退役后无排期消费,
        # word_pending/failed 失去"搜索健康"语义 (词表状态由 product_keywords
        # 反映, agent 经 vibe_keywords 查)。
    ]:
        OUT["data"][k] = c.execute(sql).fetchone()[0]
    OUT["data"]["post_store_est"] = True      # §3.42: 上值来自 reltuples 估算 (报告显示 "≈")
    # R21: sent 积压判定 (闸门语义: >20 提示未评分候选积压)
    OUT["data"]["sent_status"] = (
        "⚠️" if (OUT["data"].get("lead_sent") or 0) > 20 else "✅")
    # 2026-09-09 (职责边界巡检): rollback_pending 停用验证 — run_log
    # event='rollback_kw' 唯一来源 = v3_scheduler run_daily 执行
    # word_optimizer.rollback_pending (自动恢复旧词/换词 — 2026-09-09 已
    # 停用收归 agent, docs/backend-role-boundary-audit-fix-20260909.md)。
    # 25h 窗口跨每日一次巡检边界; 停用后应恒 0; >0 → 🔴 服务端自动词表
    # 决策复现 (巡检看板须按 🔴 处理)。
    try:
        _rb25 = c.execute(
            "SELECT COUNT(*) FROM run_log WHERE event='rollback_kw' AND ts >= ?",
            (time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() - 25 * 3600)),)).fetchone()[0]
        OUT["data"]["rollback_kw_25h"] = _rb25
        OUT["data"]["rollback_kw_status"] = "🔴" if _rb25 else "✅"
    except Exception:  # noqa: BLE001 — 表缺失/读失败降级
        OUT["data"]["rollback_kw_status"] = "⚠️"
        OUT["data"]["rollback_kw_25h"] = -1
    # 2026-09-09 (v2.2 观察期 — docs/sub-anchor-search-redesign-20260909.md):
    # 锚点化状态 (搜索面=agent sub 清单; 池=验证面; 双通道取货队列)
    try:
        _h24 = time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(time.time() - 24 * 3600))
        _v22 = {}
        # 锚点化纯净标记: 自 2026-09-09 17:25 部署起的小时后数 — ≥24 后
        # v22 观察窗口全为锚点数据 (可对比全库扫基线, compare_v22_observation.py)
        try:
            _v22["anchor_epoch_hours"] = round(
                (time.time() - time.mktime(time.strptime(
                    "2026-09-09 17:25:00", "%Y-%m-%d %H:%M:%S"))) / 3600, 1)
        except Exception:  # noqa: BLE001
            _v22["anchor_epoch_hours"] = -1
        # 池构成 (deep 90d delivered≥10 / high 7d≥1 / low 试货 — 热度腿退役)
        _v22["pool_active"] = c.execute(
            "SELECT COUNT(*) FROM sub_monitor WHERE status='active'").fetchone()[0]
        _v22["pool_retired_total"] = c.execute(
            "SELECT COUNT(*) FROM sub_monitor WHERE status='retired'").fetchone()[0]
        _v22["reserve"] = dict(c.execute(
            "SELECT tier, COUNT(*) FROM sub_reserve GROUP BY tier").fetchall() or [])
        # 取货队列 (清单 needs_pull / deep 深补拉)
        _v22["pull_req"] = dict(c.execute(
            "SELECT status, COUNT(*) FROM sub_pull_request GROUP BY status").fetchall() or [])
        try:
            _v22["pull_done_24h"] = c.execute(
                "SELECT COUNT(*) FROM sub_pull_request WHERE status='done' "
                "AND finished_at >= ?", (_h24,)).fetchone()[0]
        except Exception:  # noqa: BLE001
            _v22["pull_done_24h"] = -1
        # 清单覆盖 (多少 active 订阅已定搜索面)
        _v22["subs_active"] = c.execute(
            "SELECT COUNT(*) FROM product_subs WHERE status='active'").fetchone()[0]
        _v22["subs_with_list"] = c.execute(
            "SELECT COUNT(DISTINCT sub_id) FROM product_sub_list WHERE sub_id IN "
            "(SELECT id FROM product_subs WHERE status='active')").fetchone()[0]
        # 锚点匹配产出 (近 24h pipeline_sub: 清单内匹配的 matched/pooled)
        _v22["anchor_rounds_24h"] = 0
        _v22["anchor_matched_24h"] = 0
        _v22["anchor_pooled_24h"] = 0
        for _p, _det in c.execute(
                "SELECT product, detail FROM run_log WHERE event='pipeline_sub' "
                "AND ok=1 AND ts >= ?", (_h24,)).fetchall():
            _kv = {}
            for _seg in str(_det or "").split():
                if "=" in _seg:
                    _k2, _v2 = _seg.split("=", 1)
                    _kv[_k2] = _v2
            _v22["anchor_rounds_24h"] += 1
            _v22["anchor_matched_24h"] += int(_kv.get("matched") or 0)
            _v22["anchor_pooled_24h"] += int(_kv.get("pooled") or 0)
        OUT["v22"] = _v22
    except Exception as _v2e:  # noqa: BLE001
        OUT["v22"] = {"err": str(_v2e)[:60]}
    # 7. LLM 成本 (llm_usage.ts 时间戳列; 2026-08-24 修正: 滚动24h跨日误判
    #    → 改今日口径: ts >= 当日00:00 文本比较, 巡检=当日累计)
    _today0 = time.strftime("%Y-%m-%d 00:00:00")
    r = c.execute("""SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0),
        COALESCE(SUM(completion_tokens),0) FROM llm_usage
        WHERE ts >= ?""", (_today0,)).fetchone()
    if r:
        n, pt, ct = r
        # 2026-08-28: 缓存命中观察 (DeepSeek context caching 降本)
        # 实际成本 = miss×全价 + hit×0.02/1M + completion×全价
        _cr = c.execute("""SELECT COALESCE(SUM(cache_hit_tokens),0),
            COALESCE(SUM(cache_miss_tokens),0) FROM llm_usage
            WHERE ts >= ?""", (_today0,)).fetchone()
        hit, miss = (_cr or (0, 0))
        OUT["cost"] = {"n": n, "pt": pt, "ct": ct,
                       "yuan": round(pt * 1.94e-6 + ct * 5.81e-6, 2),
                       "cache_hit": hit, "cache_miss": miss,
                       "cache_hit_rate": round(100.0 * hit / (hit + miss), 1)
                       if (hit + miss) > 0 else 0.0,
                       "yuan_real": round(miss * 1.94e-6 + hit * 0.04e-6
                                          + ct * 5.81e-6, 2)}
        # R8 (2026-08-25): 24h 增量成本 (vs 昨日前 24h — 上浮趋势监控)
        _h24 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
        r24 = c.execute("""SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0),
            COALESCE(SUM(completion_tokens),0) FROM llm_usage
            WHERE ts >= ?""", (_h24,)).fetchone()
        if r24:
            n24, pt24, ct24 = r24
            OUT["cost"]["n_24h"] = n24
            OUT["cost"]["yuan_24h"] = round(pt24 * 1.94e-6 + ct24 * 5.81e-6, 2)
            OUT["cost"]["n_day_prev"] = max(0, n24 - n)
            # R21 (2026-08-26): LLM 归零自动判定 — 今日 0 且昨日 >0 →
            # 🔴 链路断裂; 最后调用 >24h → ⚠️ (低流量期可能正常)
            _last = c.execute("SELECT MAX(ts) FROM llm_usage").fetchone()[0]
            OUT["cost"]["last_ts"] = _last
            if n == 0 and OUT["cost"]["n_day_prev"] > 0:
                OUT["cost"]["status"] = "🔴"
                OUT["cost"]["alert"] = "今日 LLM 调用归零 (昨日有调用) — 疑似链路断裂"
            elif _last and (time.time() - time.mktime(
                    time.strptime(_last, "%Y-%m-%d %H:%M:%S"))) > 86400:
                OUT["cost"]["status"] = "⚠️"
                OUT["cost"]["alert"] = f"最后 LLM 调用 {_last} (>24h) — 低流量或链路异常"
            else:
                OUT["cost"]["status"] = "✅"
        # R21: journalctl 优化失败检测 (stderr 未落库的桥接异常)
        _fail_n = 0
        for _ln in sh("journalctl -u v3-backend --since 24h --no-pager 2>/dev/null").splitlines():
            if "LLM 优化失败" in _ln or "not enough values" in _ln or "optimizer" in _ln and "error" in _ln.lower():
                _fail_n += 1
        if _fail_n:
            OUT["cost"]["opt_fail_24h"] = _fail_n
            OUT["cost"]["status"] = "🔴"
            OUT["cost"]["alert"] = f"24h 内 {_fail_n} 条优化失败日志 (stderr)"
        # P3-3 (2026-09-03): 移除 stage_2b 时代"营销订阅自评分收敛"监控 —
        # mkt_scoring 已退役 (2026-09-02 判真单点化 — 领→评→交还由
        # lead_judge_sync + 服务端承担) — 营销 scoring_feedback 恒 0 →
        # 原块每次假 ⚠️ "领取>0 评分 0 — 收敛前提缺失" (过时监控误报)。
        # 判真健康由 mkt_check item16 (judge_sync_daily 心跳) 覆盖。
except Exception as e:
    OUT["data"]["db_err"] = str(e)[:60]
finally:
    # R32 (2026-08-26): 主 try 的 c 从未 close (每次巡检泄漏 1 连接
    # → idle in transaction 755789 阻塞 post_store DDL 全卡 2h32min
    # 实锤) → finally 必须归还 — 对齐 R24 模式
    try:
        c.close()
    except Exception:
        pass

# 4. 邮件链路
env_ok = 0
for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"):
    if sh(f"grep -c '^{k}' /opt/vibedollar/.env") != "0":
        env_ok += 1
OUT["mail"]["env_ok"] = env_ok
OUT["mail"]["proxy_ok"] = sh("grep -c '^MAIL_PROXY_URL' /opt/vibedollar/.env") != "0"
fail_n = sh("journalctl -u mcp-server --since '24 hours ago' --no-pager 2>/dev/null | grep -c '邮件发送失败\\|sent=False' || echo 0")
try:
    OUT["mail"]["send_fail_24h"] = int(fail_n.strip().splitlines()[-1])
except Exception:
    OUT["mail"]["send_fail_24h"] = -1
try:
    c = db_conn()
    r = c.execute("SELECT created_at FROM verification_codes ORDER BY id DESC LIMIT 1").fetchone()
    OUT["mail"]["last_verify"] = r[0] if r else ""
    c.close()
except Exception:
    OUT["mail"]["last_verify"] = ""

# 5. 付款链路
# 2026-08-30: 探测改 GET 服务根 — 原 POST checkout API (无 body → 422
# 预期 — 非服务故障 — 误报)。语义 = 服务在线可达即可。
# P3 (2026-09-03): 服务根多无路由 (404) — 404/4xx/5xx = 可达 (服务在线) —
# 仅 curl 000 (连接失败/超时) = down (不可达) — 供 inspect 标 🔴
# 2026-09-23 修两处:
#   ① **语义错位**: 原来 "creem" 探的是**我们自己的域名** (mcp.vibedollar.net) —— 与 Creem 支付服务无关,
#      却让报告长期显示"付款端点 creem: down"(实测外部 api.creem.io/v1/ 返回 404 = 服务在线)。
#   ② **假红**: 业务机探自己公网域名要走 CF 回环, 实测间歇 000(超时); 于是"回环抖动"被当成"付款挂了"。
#   现在: 探**真实端点** + 每个重试一次; 自家域名单独列 (000 由 inspect 判 🟡 回环)。
PAY_ENDPOINTS = [
    ("creem_api", "https://api.creem.io/v1/"),        # Creem 官方 API: 404/401/403 = 可达
    ("wechat_pay", "https://pay.keyievolution.fun/"),  # 微信支付网关
    ("mcp_host", "https://mcp.vibedollar.net/"),      # 自家 MCP 主机 (回环, 单独看)
]
for name, url in PAY_ENDPOINTS:
    code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
    if code in ("000", ""):
        time.sleep(2)
        code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
    OUT["pay"][name] = code if code and code.strip() not in ("000", "") else "down"

# 6. 资源
disk = sh("df -h / | tail -1")
try:
    OUT["res"]["disk_pct"] = [x for x in disk.split() if x.endswith("%")][0]
except Exception:
    OUT["res"]["disk_pct"] = "?"
mem = sh("free -m | head -2 | tail -1")
parts = mem.split()
if len(parts) >= 3:
    OUT["res"]["mem"] = f"{parts[2]}/{parts[1]}MB"
else:
    OUT["res"]["mem"] = "?"

# 6.4 营销管线 DB 归属
#  2026-08-25 O3 原为「防 SQLite/PG 分裂」：同时查两边，SQLite 多于 PG 就报 🔴。
#  2026-10-19 修：2026-09-06 已移除 SQLite 双后端（db.py 的 db_conn() 恒 PG），
#    SQLite 里根本没有 startup_pipeline 表 → 原实现每天抛 no such table，
#    巡检永久挂一颗假红灯（狼来了，真红灯会被淹）。分裂已不可能，只查 PG。
try:
    _pg_c = db_conn()
    _n_pg = _pg_c.execute("SELECT COUNT(*) FROM startup_pipeline").fetchone()[0]
    _pg_c.close()
    OUT["mkt"] = {"pg": _n_pg, "status": "✅"}
except Exception as e:
    OUT["mkt"] = {"err": str(e)[:60], "status": "❌"}

# 6.5 MCP 吞吐 (2026-08-25: gunicorn 触发点监控 — mcp_usage 计数)
try:
    c = db_conn()
    _h24 = time.strftime("%Y-%m-%d %H:00", time.localtime(time.time() - 86400))
    _rows = c.execute(
        "SELECT ts_hour, SUM(req_count) AS n FROM mcp_usage "
        "WHERE ts_hour >= ? GROUP BY ts_hour ORDER BY ts_hour", (_h24,)).fetchall()
    _TRIG = 15120  # R21 注释: 4.2 req/s × 3600s — 假设 gunicorn 30% 容量, worker 数变化需同步  # 4.2 req/s × 3600 — 吞吐 >30% 容量 (14 req/s) 持续 = 多 worker 触发点
    if _rows:
        _peak = max(r[1] for r in _rows)
        OUT["mcp"] = {"peak_req_h": _peak, "trigger_req_h": _TRIG,
                      "recent_1h": _rows[-1][1],
                      "status": ("🟠 超触发点 — 建议 gunicorn 多 worker"
                                 if _peak >= _TRIG else "✅")}
    else:
        OUT["mcp"] = {"peak_req_h": 0, "trigger_req_h": _TRIG,
                      "status": "ℹ️ 无数据 (埋点后积累)"}
    c.close()
except Exception as e:
    OUT["mcp"] = {"err": str(e)[:60], "status": "❌"}

# 7.5 爬虫抓取观察 (2026-08-28 GSC DNS 验证后 — Google/AI 爬虫主动抓取监控)
# 数据源: nginx access.log (CF 回源保留 UA — Googlebot/GPTBot 等可见)
try:
    _crawl = {}
    for _ua, _key in (("Googlebot", "google"), ("GPTBot", "gptbot"),
                      ("Bingbot", "bing"), ("ClaudeBot", "claude"),
                      ("PerplexityBot", "perplexity"),
                      ("Bytespider", "bytespider")):
        _f = "/var/log/nginx/access.log"
        if os.path.exists(_f):
            _n = 0
            _last = ""
            with open(_f, errors="ignore") as _fh:
                for _l in _fh:
                    if _ua in _l:
                        _n += 1
                        try:
                            _last = _l.split()[3].strip("[").split(":")[0] or _last
                        except Exception:  # noqa: BLE001
                            pass
            _crawl[_key] = {"n24h": _n, "last": _last}
    OUT["crawl"] = _crawl
except Exception as e:
    OUT["crawl"] = {"err": str(e)[:60]}

# 7.6 文章爬虫表现 (2026-09-01 — 文章生命周期③a — nginx 日志文章级统计)
# 每篇文章 (/blog/{slug}/) 被 Googlebot/GPTBot/Claude/Perplexity 抓取次数
# — SEO/GEO 代理信号 (GSC API 凭证受阻的自动替代)
try:
    _bp = {}
    _bots = ("Googlebot", "GPTBot", "ClaudeBot", "PerplexityBot", "Bingbot")
    _f = "/var/log/nginx/access.log"
    if os.path.exists(_f):
        for _l in open(_f, errors="ignore"):
            if "/blog/" not in _l:
                continue
            if not any(_b in _l for _b in _bots):
                continue
            _m = re.search(r"/blog/([a-z0-9-]{5,80})/", _l)
            if _m:
                _s = _m.group(1)
                _e = _bp.setdefault(_s, {"n24h": 0, "bots": []})
                _e["n24h"] += 1
                _bot = next((_b for _b in _bots if _b in _l), "")
                if _bot and _bot not in _e["bots"]:
                    _e["bots"].append(_bot)
    OUT["blog_perf"] = dict(sorted(_bp.items(), key=lambda x: -x[1]["n24h"])[:8])
except Exception as e:
    OUT["blog_perf"] = {"err": str(e)[:60]}

# 7.7 sitekw 效果回读 (#28 — 2026-09-01 — B5 效果反馈环②)
# 读 metrics sitekw_applied 基线 → 当前页面 bot 抓取 → 对比 (7 天窗口)
try:
    _skw = {"has_baseline": False}
    import json as _j2
    _mk = "/opt/vibedollar/marketing/marketing.db"
    if os.path.exists(_mk):
        _c2 = sqlite3.connect(_mk)
        _row = _c2.execute(
            "SELECT value, created_at FROM metrics WHERE key='sitekw_applied' "
            "ORDER BY created_at DESC LIMIT 1").fetchone()
        _c2.close()
        if _row:
            _base = _j2.loads(_row[0])
            # 2026-09-01 review: 7 天窗口 — 基线距今 >7 天标注过期 (待下次
            # 应用覆盖 — 否则旧基线对比无限显示); 基线/回读均为 access.log
            # 累计计数 (非 24h — 注释修正 — 差值 = 应用后增长)
            _skw = {"has_baseline": True, "applied_at": _row[1],
                    "base_pages": _base.get("pages_crawl", {}),
                    "refs_n": len(_base.get("refs", []))}
            try:
                import datetime as _dt
                _age = (time.time() - time.mktime(_dt.datetime.strptime(
                    str(_row[1])[:10], "%Y-%m-%d").timetuple())) / 86400
                _skw["age_days"] = int(_age)
                _skw["window"] = ("观察中(<7天)" if _age < 7
                                  else "基线过期(待下次应用)")
            except Exception:  # noqa: BLE001
                _skw["window"] = "?"
            # 当前页面爬虫 (同基线解析 — 累计计数)
            _pages = {"/": "home", "/llms.txt": "llms",
                      "/pricing.html": "pricing", "/about.html": "about"}
            _cur = {}
            _bots = ("Googlebot", "GPTBot", "ClaudeBot", "PerplexityBot")
            _f = "/var/log/nginx/access.log"
            if os.path.exists(_f):
                for _l in open(_f, errors="ignore"):
                    if not any(_b in _l for _b in _bots):
                        continue
                    try:
                        _path = _l.split('"')[1].split(" ")[1] if '"' in _l else ""
                    except Exception:  # noqa: BLE001
                        continue
                    for _p, _k in _pages.items():
                        if _path == _p:
                            _cur[_k] = _cur.get(_k, 0) + 1
            _skw["cur_pages"] = _cur
    OUT["sitekw_effect"] = _skw
except Exception as e:
    OUT["sitekw_effect"] = {"err": str(e)[:60]}

# 7. 业务运营指标 (2026-08-22 用户定稿: 获客漏斗/收入/扣费/钱包)
try:
    # R-18 (2026-09-02 rereview): 原 6 处硬编码 '2026-08-22' (上线日) —
    # 今日指标永远统计上线日数据 — inspect '今日注册 0' 告警永久失效 —
    # 改动态日期
    _biz_today = time.strftime("%Y-%m-%d") + "%"
    c = db_conn()
    biz = OUT.setdefault("biz", {})
    # 账号类型口径 (2026-09-04): account_kind = customer(真实客户)/test(内部
    # 测试)/internal(营销舰队). 原 is_marketing=0 ≠ 客户 — vibe_verify 注册的
    # 测试 key (vibedollar_+hex, 空 email/created, tier 测试赋值) 混入 →
    # '用户34/pro22' 全假. 列缺失时降级 is_marketing=0 (旧口径, 告警).
    _ak_col = [r[1] for r in c.execute("PRAGMA table_info(api_keys)").fetchall()]
    if "account_kind" in _ak_col:
        _cust_sql = "account_kind='customer'"
        _ak_ok = True
    else:  # 迁移未跑 → 降级 (宁可保守旧口径也要可运行)
        _cust_sql = "is_marketing=0"
        _ak_ok = False
    # 获客漏斗 — 客户口径
    biz["users_total"] = c.execute(
        "SELECT COUNT(*) FROM api_keys WHERE " + _cust_sql).fetchone()[0]
    if _ak_ok:
        biz["users_internal"] = c.execute(
            "SELECT COUNT(*) FROM api_keys WHERE account_kind='internal'"
        ).fetchone()[0]
        biz["users_test"] = c.execute(
            "SELECT COUNT(*) FROM api_keys WHERE account_kind='test'"
        ).fetchone()[0]
    else:  # 降级: 营销舰队 + 测试特征
        biz["users_internal"] = c.execute(
            "SELECT COUNT(*) FROM api_keys WHERE is_marketing=1 "
            "OR api_key LIKE 'vibedollar_b_line_%'").fetchone()[0]
        biz["users_test"] = c.execute(
            "SELECT COUNT(*) FROM api_keys WHERE is_marketing=0 AND "
            "(created_at IS NULL OR email IS NULL OR email='' OR "
            "email LIKE '%test%' OR email LIKE '%vibedollar.dev%' OR "
            "email LIKE '%vibedollar.test%')").fetchone()[0]
    biz["users_today"] = c.execute(
        "SELECT COUNT(*) FROM api_keys WHERE created_at LIKE ? AND "
        + _cust_sql, (_biz_today,)).fetchone()[0]
    biz["tiers"] = dict(c.execute(
        "SELECT tier, COUNT(*) FROM api_keys WHERE " + _cust_sql
        + " GROUP BY tier").fetchall())
    # 付费客户: 真实充值/扣费痕迹 (排除 welcome_credit 赠额) —
    # 2026-09-04 用户定调: 实际无付费用户 (测试 tier 赋值不算)
    biz["paid_customers"] = c.execute(
        "SELECT COUNT(DISTINCT a.api_key) FROM api_keys a JOIN credit_logs cl "
        "ON cl.api_key=a.api_key WHERE " + _cust_sql.replace("account_kind", "a.account_kind")
        + " AND cl.amount_usd > 0 AND (cl.credit_type IS NULL OR cl.credit_type='' "
        "OR LOWER(cl.credit_type) NOT LIKE '%welcome%')").fetchone()[0]
    biz["verify_today"] = c.execute(
        "SELECT COUNT(*) FROM verification_codes WHERE created_at LIKE ?",
        (_biz_today,)).fetchone()[0]
    biz["verify_ok_today"] = c.execute(
        "SELECT COUNT(*) FROM verification_codes WHERE verified=1 AND created_at LIKE ?",
        (_biz_today,)).fetchone()[0]
    # 收入: 充值入账 (今日)
    biz["credit_today_usd"] = round(c.execute(
        "SELECT COALESCE(SUM(amount_usd),0) FROM credit_logs WHERE ts LIKE ?",
        (_biz_today,)).fetchone()[0], 2)
    biz["credit_today_n"] = c.execute(
        "SELECT COUNT(*) FROM credit_logs WHERE ts LIKE ?",
        (_biz_today,)).fetchone()[0]
    biz["credit_total_usd"] = round(c.execute(
        "SELECT COALESCE(SUM(amount_usd),0) FROM credit_logs").fetchone()[0], 2)
    # 订阅 — 客户 active 订阅 (PG product_subs × account_kind='customer')
    biz["subs_active"] = c.execute(
        "SELECT COUNT(*) FROM product_subs ps JOIN api_keys a "
        "ON a.api_key=ps.api_key WHERE ps.status='active' AND "
        + _cust_sql.replace("account_kind", "a.account_kind")).fetchone()[0]
    if not _ak_ok:
        biz["ak_note"] = "account_kind 未迁移 — 客户口径降级 is_marketing=0 (待跑 backfill)"
    # 扣费: delivered_log 今日 (需确认列, 用 count 兜底)
    dcols = [r[1] for r in c.execute("PRAGMA table_info(delivered_log)")]
    if "delivered_at" in dcols:
        biz["delivered_today"] = c.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE delivered_at LIKE ?",
            (_biz_today,)).fetchone()[0]
    elif "ts" in dcols:
        biz["delivered_today"] = c.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE ts LIKE ?",
            (_biz_today,)).fetchone()[0]
    else:
        biz["delivered_today"] = -1  # 列不确定, 标记待人工
    c.close()
    # 付费事件异常信号 (creem_events.db): 事件存在但未处理
    try:
        c2 = sqlite3.connect("/opt/vibedollar/creem_payment/creem_events.db")
        ev = c2.execute("SELECT COUNT(*) FROM creem_webhook_events").fetchone()[0]
        unh = c2.execute(
            "SELECT COUNT(*) FROM creem_webhook_events WHERE status != 'handled'").fetchone()[0]
        biz["creem_events"] = ev
        biz["creem_unhandled"] = unh
        c2.close()
    except Exception:
        biz["creem_events"] = -1
        biz["creem_unhandled"] = -1
except Exception as e:
    OUT["biz"] = {"err": str(e)[:60]}

# 7.8 PG 活动连接巡检 (#601 P1-④ — 2026-09-02 — 连接池健康可见)
# pg_stat_activity 计数 — >15 告警 (池 40 — desc-fetch 泄漏曾占满 20)
try:
    import os as _os_pg
    _os_pg.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    # 2026-09-15 (P1): 不再内置 DSN 兜底 —— 缺则明确报错（外层 try 会记进 OUT["pg_conn"]）
    if not _os_pg.environ.get("VIBEDOLLAR_PG_DSN"):
        raise RuntimeError("缺少 VIBEDOLLAR_PG_DSN（不兜底）")
    import sys as _sys_pg
    _sys_pg.path.insert(0, "/opt/vibedollar")
    from vibedollar_v2.pipeline.db import db_conn as _pgc
    _pg = _pgc()
    _n = _pg.execute(
        "SELECT COUNT(*) FROM pg_stat_activity WHERE datname='vibedollar'"
    ).fetchone()[0]
    _pg.close()
    OUT["pg_conn"] = {"n": _n, "warn": _n > 15}
except Exception as e:
    OUT["pg_conn"] = {"err": str(e)[:60]}

# 8. SEO/GEO 每日基础检查 (2026-08-22: 爬虫视角站点可访问性)
try:
    seo = OUT.setdefault("seo", {})

    # 2026-09-23 (owner 让详解"SEO 外部探针" + 排查假红): 业务机 curl **自己的公网域名**要走
    #   Cloudflare 回环, 实测两种抖动:
    #     ① 状态码 000 (连接/超时) —— 之前把"回环抖动"报成"站点挂了";
    #     ② **状态码 200 但 body 是空的** (实测 /sitemap.xml 与 /robots.txt 连续 3 次 0 字节,
    #        而同一时刻**源站** 778B/341B 完全正常) —— 之前会把"取不到内容"算成
    #        "sitemap 空 / robots 缺 Sitemap 引用 / llms 不含 mcp", 全是假事实。
    #   所以每个 URL 记三样: code (外部码) / origin_code (本机源站码) / body_src (内容取自哪) ,
    #   内容提取**外部空就重试, 再空就退回源站**, 并把来源写进回执供 inspect 判级。
    for name, url, check in [
        ("home", "https://vibedollar.net/", "200"),
        ("robots", "https://vibedollar.net/robots.txt", "robots"),
        ("sitemap", "https://vibedollar.net/sitemap.xml", "sitemap"),
        ("llms", "https://vibedollar.net/llms.txt", "llms"),
    ]:
        code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
        if code in ("000", ""):
            time.sleep(2)
            code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
        _path = url.split("vibedollar.net", 1)[-1] or "/"
        _ocode = sh("curl -s -m 8 -o /dev/null -w '%{http_code}' -H 'Host: vibedollar.net' "
                    f"'http://127.0.0.1{_path}'")
        seo[name] = {"code": code, "origin_code": _ocode}
        if check != "200":
            # body: 外部 (空则重试一次) → 退回源站; 记来源
            body, src = "", "empty"
            for _try in range(2):
                body = sh(f"curl -s -m 12 '{url}'")
                if body.strip():
                    src = "external"
                    break
                time.sleep(2)
            if not body.strip():
                body = sh("curl -s -m 8 -H 'Host: vibedollar.net' 'http://127.0.0.1" + _path + "'")
                src = "origin" if body.strip() else "empty"
            seo[name]["body_src"] = src
            if check == "robots":
                seo[name]["has_sitemap_ref"] = "Sitemap" in body
            if check == "sitemap":
                seo[name]["urls"] = body.count("<url>")
            if check == "llms":
                seo[name]["has_mcp"] = "mcp" in body.lower()
    # 2026-08-23: SEO/GEO 指标验证 — nginx 访问日志 (blog 访问 + AI 爬虫)
    # 2026-09-23: 这行在我重写上面那段时**被误删** → NameError → 整段 SEO 变成 {"err": ...}
    #   (报告里 SEO 段直接空掉, 而且没有任何告警)。教训: try/except 吞掉整段的写法必须有
    #   "探针自己失败要可见"的出口 —— inspect.py 现在会把 seo.err 渲染成 🟡。
    alog = "/var/log/nginx/access.log"
    if os.path.exists(alog):
        seo["visits_blog_today"] = sh(
            f"grep 'blog/' {alog} | grep -vE 'api|graphql|rest|[.]env|[.]git|wp-|admin' "
            f"| grep -c 'blog/' | head -1") or "0"
        seo["crawlers"] = {}
        for bot in ("GPTBot", "CCBot", "anthropic", "claude", "Googlebot"):
            n = sh(f"grep -c '{bot}' {alog}") or "0"
            if n != "0":
                seo["crawlers"][bot] = n
except Exception as e:
    OUT["seo"] = {"err": str(e)[:60]}

# 9. 优化流程 + 订阅交付深度检查 (2026-08-23 用户定调: 达标/正常判断)
# R21 (2026-08-26): free 达标线 = FREE_MONTHLY_CAP 30 (demo 上限) —
# 原 800 远高于实际 → free 订阅永久 LOW 误报 (与 mcp_server R17 同口径)
QUOTAS = {"free": 30, "starter": 800, "pro": 3000}
try:
    c = db_conn()
    today_ts = time.strftime("%Y-%m-%d")
    month = today_ts[:7]

    # ── 9a. 优化是否正常 ──
    # 2026-09-12 (owner 定调「都清理」): 数据源 optimize_log → optimize_events。
    # optimize_log 已停写 (最后 2026-09-05 12:13, 写入代码注释) 并已 DROP;
    # 现役优化台账 = optimize_events (agent/app 经 vibe_opt_log 写)。本段原读
    # optimize_log 已停写 → 本段原先读它, 等于一直用 09-05 的陈旧水位, 会误报。
    opt = OUT.setdefault("opt", {})
    opt["today"] = c.execute(
        "SELECT COUNT(*) FROM optimize_events WHERE date=?", (today_ts,)).fetchone()[0]
    # 优化明细 (今日各产品: 时间/新词数)
    opt["detail"] = []
    for r in c.execute(
            "SELECT ts, product, n_new_kw, n_replaced FROM optimize_events "
            "WHERE date=? ORDER BY ts", (today_ts,)):
        opt["detail"].append(f"{r[0][11:16]}|{str(r[1])[:20]}|+{r[2]}/-{r[3]}")
    # 2026-09-15 (owner 定调): **删除"逐订阅饿死"(原 opt.starv) 监控**。
    #   它属于"服务端负责把线索交付到每个订阅"的旧形态 —— 判据曾是
    #   "该订阅近 24h 入池新增 = 0 且今日无优化动作" ⇒ 服务端没喂到 = 饿死。
    #   现在 **agent 端与 APP 端直接关联、服务端收缩为仅数据供应**,
    #   "某个订阅有没有被喂到"不再是服务端的失败模式 → 该判据**已失效**,
    #   继续报只制造噪音 (历史上还反复误报营销订阅: 交还 agent 后
    #   lead_judge_sync 每日清空池子, 瞬时 new=0 是正常稳态)。
    #   ⚠️ 数据**供应**侧的健康由 §14b (catalog_c6 分带推进) 与 §data 承担。
    #      **不要再把逐订阅的 starving 判据加回来。**
    # 优化失败检测: guard 触发数 vs 今日优化事件数 (触发但无记录 = 失败)
    g_trig = c.execute(
        "SELECT COUNT(*) FROM run_log WHERE event='guard' AND ts LIKE ? "
        "AND detail LIKE '%triggered>0%'", (f"{today_ts}%",)).fetchone()[0]
    opt["fail_candidates"] = g_trig
    # 完整事件历史统计 (optimize_events, 2026-08-23)
    opt["events"] = dict(c.execute(
        "SELECT outcome, COUNT(*) FROM optimize_events WHERE date=? GROUP BY outcome",
        (today_ts,)).fetchall())
    opt["ev_fail"] = []
    for r in c.execute(
            "SELECT ts, product, reason FROM optimize_events "
            "WHERE date=? AND outcome='failed' ORDER BY id DESC LIMIT 5",
            (today_ts,)):
        opt["ev_fail"].append(f"{r[0][11:16]}|{str(r[1])[:18]}|{r[2]}")

    # ── 9b. 订阅交付是否达标 ──
    subs = OUT.setdefault("subs", {})
    subs["active"] = c.execute(
        "SELECT COUNT(*) FROM product_subs WHERE status='active'").fetchone()[0]
    subs["per_sub"] = []
    subs["abnormal"] = []
    for r in c.execute(
            "SELECT s.id, s.api_key, substr(s.product,1,24), s.product_id "
            "FROM product_subs s WHERE s.status='active'"):
        sid, key, prod, pid = r
        # 配额 (按 api_key tier)
        tier = c.execute("SELECT tier FROM api_keys WHERE api_key=?",
                         (key,)).fetchone()
        tier = (tier[0] if tier else "free") or "free"
        quota = QUOTAS.get(tier, 800)
        used = c.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
            (key, f"{month}%")).fetchone()[0]
        # 候选: 存量 + 今日新增
        cand = c.execute("SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
                         (sid,)).fetchone()[0]
        cand_today = c.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND created_at LIKE ?",
            (sid, f"{today_ts}%")).fetchone()[0]
        # 达标判断: 候选积累足够 (存量+今日) 或 已交付达标
        # comp 竞品监控订阅豁免 (2026-08-31): comp_01 key = 知识库入料端
        # (永不退订 — B4 轨道感知) — 交付 0 是设计行为 (内部监控不消费
        # 交付配额) — 原判定误报 WARN/LOW (sub285/278/287/288)
        if "vibedollar_comp_" in str(key):
            subs["per_sub"].append(
                f"sub{sid}:{prod}|{tier}|候选{cand}+{cand_today}/日|"
                f"交付{used}/{quota}|OK(comp豁免)")
            continue
        # P3 (2026-09-03 用户定稿): vibedollar_mkt_ 自订阅 (营销 dogfood +
        # 内容证据 feed + 自跑 cold 案例) — 自家账号无客户承诺语义 — 交付
        # 0/欠产是内部管线状态非客户未达标 — 豁免 (消'未达标 12'噪音 —
        # 原按 pro 3000/月线误报 WARN/LOW)
        if "vibedollar_mkt_" in str(key):
            subs["per_sub"].append(
                f"sub{sid}:{prod}|{tier}|候选{cand}+{cand_today}/日|"
                f"交付{used}/{quota}|OK(自订阅豁免)")
            continue
        met = (cand + cand_today >= 20) or (used >= quota)
        status = "OK" if met else ("WARN" if cand + cand_today >= 5 else "LOW")
        subs["per_sub"].append(
            f"sub{sid}:{prod}|{tier}|候选{cand}+{cand_today}/日|交付{used}/{quota}|{status}")
        if status != "OK":
            subs["abnormal"].append(f"sub{sid}:{prod}({status})")
    subs["delivered_24h"] = c.execute(
        "SELECT COUNT(*) FROM delivered_log WHERE ts LIKE ?",
        (f"{today_ts}%",)).fetchone()[0]
    subs["delivered_month"] = c.execute(
        "SELECT COUNT(*) FROM delivered_log WHERE ts LIKE ?",
        (f"{month}%",)).fetchone()[0]
    # 邮件健康 (2026-08-23 养号监控: 发送/退信 — 退信+回复间接监控)
    mail = OUT.setdefault("mail", {})
    try:
        mail["sent_today"] = c.execute(
            "SELECT COUNT(*) FROM outreach_log WHERE ts LIKE ?",
            (f"{today_ts}%",)).fetchone()[0]
        mail["sent_week"] = c.execute(
            "SELECT COUNT(*) FROM outreach_log WHERE ts >= ?",
            (time.strftime("%Y-%m-%d", time.localtime(time.time() - 7*86400)),)).fetchone()[0]
        mail["fail_total"] = c.execute(
            "SELECT COUNT(*) FROM outreach_log WHERE ok=0").fetchone()[0]
        mail["replied"] = 0  # 回复走 hello@ 转发 — 人工在邮箱确认后更新 (暂占位)
    except Exception as e2:
        mail["outreach_err"] = str(e2)[:50]
except Exception as e:
    OUT["opt"] = {"err": str(e)[:80]}

# 10. 数据完整性检查 (2026-08-26: R12/R13 监控 — 约束存在/重复/生成列/映射)
try:
    from vibedollar_v2.pipeline.db import is_pg as _is_pg
    if not _is_pg():
        OUT["integrity"] = {"status": "⚪", "note": "非 PG 模式跳过"}
    else:
        c10 = db_conn()
        ci = OUT.setdefault("integrity", {})
        ci["unique"] = {}
        for t, con in (("credit_logs", "uq_credit_provider_sub"),
                       ("products", "uq_products_name"),
                       ("notification_log", "uq_notification_log")):
            try:
                r = c10.execute("SELECT COUNT(*) FROM pg_constraint WHERE conname=%s",
                                (con,)).fetchone()
                ci["unique"][t] = bool(r and r[0])
            except Exception:
                ci["unique"][t] = False
        # C5 (2026-09-11 §2.4.2): lead_pool 唯一键 = (sub_id, url_hash) 的**唯一索引**
        # (不是 pg_constraint — CREATE UNIQUE INDEX 只进 pg_indexes)
        try:
            r = c10.execute("SELECT COUNT(*) FROM pg_indexes "
                            "WHERE indexname='uq_lead_pool_sub_urlhash'").fetchone()
            ci["unique"]["lead_pool"] = bool(r and r[0])
            ci["unique"]["lead_pool_legacy_url_index"] = bool(c10.execute(
                "SELECT COUNT(*) FROM pg_indexes WHERE indexname IN "
                "('uq_lead_pool_sub_url','idx_lead_sub_url')").fetchone()[0])
        except Exception:
            ci["unique"]["lead_pool"] = False
        # lead_pool 重复 (约束应防 — >0 = 去重失效; C5 起按 url_hash 判重)
        n_dup = c10.execute(
            "SELECT COALESCE(SUM(x.c),0) FROM (SELECT COUNT(*)-1 AS c FROM lead_pool "
            "WHERE COALESCE(url_hash,'') <> '' "
            "GROUP BY sub_id, url_hash HAVING COUNT(*)>1) x").fetchone()[0]
        ci["lead_dup"] = int(n_dup or 0)
        # post_store tsv NULL (生成列应全算 — >0 = 生成列异常)
        n_null = c10.execute("SELECT COUNT(*) FROM post_store WHERE tsv IS NULL").fetchone()[0]
        ci["tsv_null"] = int(n_null or 0)
        # 行业映射未回填活跃订阅 —— 2026-09-12 起 product_industries 已清理
        # (行业词链随帖驱动停用而废弃), 该项无意义 → 置 -1 表示"已下线"。
        ci["unmapped_subs"] = -1
        # R21: delivered_log 唯一索引 (D5 补建 — R12 同族监控)
        try:
            _idx = c10.execute(
                "SELECT COUNT(*) FROM pg_indexes WHERE indexname=%s",
                ("uq_delivered_log",)).fetchone()
            ci["delivered_idx"] = bool(_idx and _idx[0])
        except Exception:
            ci["delivered_idx"] = False
        ci["status"] = ("✅" if (n_dup == 0 and n_null == 0
                             and all(ci["unique"].values())
                             and ci.get("delivered_idx")) else "⚠️")
        # P3 收口 (2026-09-03): c10 未 close — 成功路径归还
        try:
            c10.close()
        except Exception:  # noqa: BLE001
            pass
except Exception as e:
    OUT["integrity"] = {"err": str(e)[:80], "status": "❌"}
    # P3 收口: 异常路径也归还 c10 (若已定义)
    try:
        c10.close()
    except Exception:  # noqa: BLE001
        pass

# 11.5. 候选质量 (R35 P2-③ 2026-08-27: 数据流健康 — 带 kw 率;
# 2026-09-12: 行业词项移除 —— industry_keywords 已清理, 原来的
# ind_active/ind_retired 与 "_qa>0" 判据一并去掉)
try:
    q = OUT.setdefault("quality", {})
    _qt = c.execute("SELECT COUNT(*) FROM lead_pool WHERE status IN ('new','sent')").fetchone()[0]
    _qk = c.execute("SELECT COUNT(*) FROM lead_pool WHERE status IN ('new','sent') AND kw != ''").fetchone()[0]
    q["kw_rate"] = round(_qk / max(_qt, 1) * 100, 1)
    # 判定: 候选应带 kw (P0-① 后新候选全带 — >50% 即健康方向;
    # 旧候选无 kw 占存量 — 趋势应上升)
    q["status"] = "✅" if _qk > 0 else "⚠️"
except Exception as e:
    OUT["quality"] = {"err": str(e)[:60], "status": "⚠️"}

# 11. 备份健康 (R28 2026-08-26: PG dump 新鲜度/大小/轮转 — 备份故障可巡检)
# ⚠️ 2026-10-15 修复: 判据停留在 **2026-09-17 分层之前** —— 原先只 `os.listdir` 顶层,
#   而生产者从那天起把 dump 写进 **meta/ (日备) 与 full/ (周备)** 子目录 (见
#   ops/pg_backup.sh)。于是顶层只剩迁移前的 7 个遗留扁平 dump (09-10~09-16),
#   判据读到的"最新"永远是 09-16 → **每天误报 🔴「备份停摆」**(实测 709h / 29.5 天)。
#   实测真相: `meta/vibedollar_meta_<今天>_0300.dump` 天天在产, `backup.status` = OK,
#   cron `0 3 * * * /opt/vibedollar/ops/pg_backup.sh` 正常, `backup.log` 每天 OK。
#   同时补两件本来就该有的:
#     · 读 `backup.status` (生产者自报 key=value; pg_backup.sh 注释写明"巡检直接读")
#       —— 这样"生产者死了"与"没拉到东西"能分开; 此前 ops_check **从不读它**;
#     · 单列遗留扁平 dump 的份数/体积 (pg_backup.sh:110 的 `tail -n +8` 让这 7 份
#       **永远留下**: 只有新扁平 dump 才把它挤下去, 而新文件不再产生 → 实测 ~4.6GB 白占盘)。
#       **只报不删** (回收属 owner 决策)。
try:
    bd = OUT.setdefault("backup", {})
    _bk = "/opt/vibedollar/data/backups"
    _meta_dir = os.path.join(_bk, "meta")
    _full_dir = os.path.join(_bk, "full")

    def _newest(d, pat):
        try:
            _fs = [os.path.join(d, f) for f in os.listdir(d)
                   if fnmatch.fnmatch(f, pat)]
        except Exception:  # noqa: BLE001
            return ""
        return max(_fs, key=os.path.getmtime) if _fs else ""

    def _cnt(d, pat):
        try:
            return len([f for f in os.listdir(d) if fnmatch.fnmatch(f, pat)])
        except Exception:  # noqa: BLE001
            return 0

    # 生产者自报 (单行 key=value)
    _ps = {}
    try:
        with open(os.path.join(_bk, "backup.status"), encoding="utf-8") as _fh:
            for _ln in _fh:
                if "=" in _ln:
                    _k, _v = _ln.split("=", 1)
                    _ps[_k.strip()] = _v.strip()
    except Exception:  # noqa: BLE001
        pass
    bd["producer"] = _ps.get("status", "?")
    bd["producer_ts"] = _ps.get("ts", "")

    _m = _newest(_meta_dir, "vibedollar_meta_*.dump")
    _f = _newest(_full_dir, "vibedollar_full_*.dump")
    bd["meta_count"] = _cnt(_meta_dir, "vibedollar_meta_*.dump")
    bd["full_count"] = _cnt(_full_dir, "vibedollar_full_*.dump")
    _legacy = [f for f in os.listdir(_bk) if fnmatch.fnmatch(f, "vibedollar_*.dump")]
    if _legacy:
        bd["legacy_flat_n"] = len(_legacy)
        bd["legacy_flat_mb"] = round(
            sum(os.path.getsize(os.path.join(_bk, f)) for f in _legacy) / 1048576, 1)

    if not _m:
        bd["status"] = "🔴"
        bd["alert"] = "meta/ 无元数据 dump (备份从未成功?)"
    else:
        _age_h = (time.time() - os.path.getmtime(_m)) / 3600
        _size = os.path.getsize(_m)
        bd["latest"] = os.path.basename(_m)
        bd["age_h"] = round(_age_h, 1)
        bd["size_mb"] = round(_size / 1048576, 1)
        if _ps.get("status") == "FAIL":
            bd["status"] = "🔴"
            bd["alert"] = ("生产者自报 FAIL (stage=%s) %s"
                           % (_ps.get("stage", "?"), (_ps.get("detail") or "")[:60]))
        elif _age_h > 26:
            bd["status"] = "🔴"
            bd["alert"] = f"元数据 dump {_age_h:.0f}h 前 (超 24h — 备份停摆?)"
        elif _size == 0:
            bd["status"] = "🔴"
            bd["alert"] = "元数据 dump 大小 0 (损坏?)"
        elif bd["meta_count"] > 8:
            bd["status"] = "🟡"
            bd["alert"] = f"元数据 dump 数 {bd['meta_count']} > 8 (轮转失效?)"
        else:
            bd["status"] = "✅"
    # 周备 (周日): 阈值放宽到 14 天 —— 停两周才是问题 (元数据每日更新会掩盖它)
    if _f:
        bd["full_age_d"] = round((time.time() - os.path.getmtime(_f)) / 86400, 1)
        if bd["full_age_d"] > 14 and bd["status"] == "✅":
            bd["status"] = "🟡"
            bd["alert"] = f"语料全量 dump {bd['full_age_d']:.0f} 天前 (周备停跑?)"
except Exception as e:
    OUT["backup"] = {"status": "⚠️", "err": str(e)[:60]}

# 13. site 页面完整性 (2026-08-27 首页回退事故防复发 — geo_generator
# 曾覆盖产品首页为案例库首页)
OUT["site"] = {}
try:
    site_dir = "/opt/vibedollar/site"

    def _page(name):
        try:
            return open(os.path.join(site_dir, name),
                        encoding="utf-8", errors="ignore").read()
        except Exception:
            return ""

    _idx = _page("index.html")
    _issues = []
    # 首页 title 级检查 (2026-08-31 事故复盘: 原 body 检查 "Find the
    # customers..." 被 blog 页 footer 品牌行共享 — 首页=blog 版时不触发。
    # review 加固: 结构性检查 (title 非空 + 含 'vibedollar' + 非 'Blog' 前缀)
    # — 对 B5 改 title 措辞鲁棒 — 不耦合业务文案; search None 保护)
    _t = re.search(r"<title[^>]*>(.*?)</title>", _idx, re.S) if _idx else None
    _home_title = _t.group(1).strip() if _t else ""
    OUT["site"]["home_title"] = _home_title[:80]
    if not _home_title:
        _issues.append("首页无 title 标签 (可能被覆盖为非 HTML)")
    elif "vibedollar" not in _home_title.lower():
        _issues.append(f"首页 title 缺品牌词: {_home_title[:40]}")
    elif _home_title.startswith("Blog"):
        _issues.append(f"首页 title 是 blog 版: {_home_title[:40]}")
    if "Indie Hacker Revenue" in _idx:
        _issues.append("首页是案例库版 (geo 误覆盖)")
    for _pg in ("pricing.html", "about.html", "blog/index.html", "sitemap.xml"):
        if not _page(_pg):
            _issues.append(f"缺页面 {_pg}")
    # 对称加固 (review 建议3): pricing/about title 级检查 (同类多文件覆盖事故)
    for _pg in ("pricing.html", "about.html"):
        _pg_t = re.search(r"<title[^>]*>(.*?)</title>", _page(_pg), re.S)
        _pg_title = _pg_t.group(1).strip() if _pg_t else ""
        if _pg_title and "vibedollar" not in _pg_title.lower():
            _issues.append(f"{_pg} title 缺品牌词: {_pg_title[:30]}")
    _blog = _page("blog/index.html")
    if _blog and "b2b-leadgen-reddit-demand" not in _blog:
        _issues.append("blog 目录页缺最新文 (b2b-leadgen)")
    _sm = _page("sitemap.xml")
    if _sm and "/blog/" not in _sm:
        _issues.append("sitemap 无 blog 项")
    OUT["site"] = {"status": "✅" if not _issues else "🔴",
                   "issues": _issues[:5] if _issues else "ok",
                   "home_title": OUT["site"].get("home_title", "")}
except Exception as e:
    OUT["site"] = {"status": "⚠️", "err": str(e)[:60]}

# 11. 语料接力 (C2→C6→C2'→P1→P2) — 2026-09-12
# 背景: 巡检原先**完全不看**这条链路 —— C2 (目录体量回填) 由 systemd 接力驱动,
# 进度只写文件日志 (_pool_phase.log), 不写 run_log, 所以心跳机制看不见;
# 进程级崩溃有 systemd 兜底, 但"进程活着、进度停滞"(如长冷却/卡桶) 没人知道。
# 这里给出: 接力服务态 + C2 剩余/速率 + **停滞判定** + 接力日志新鲜度 + 限流冷却。
try:
    _pool: dict = {}
    # ── 2026-09-16 (A): **当前阶段 + 阶段内耗时** —— 直接观测接力走到哪一步 ──
    #   背景: 原先 §11 只能靠"sub_catalog.updated_at 多久没动"**侧面猜**"可能卡了"
    #   (告警文案还写成"C2 体检停滞"), 而 **P1/P2 根本不写 sub_catalog** ——
    #   2026-09-15 那次 P1 坏了 4 小时(✗3,319/✓1), 报告只能说"停滞 227 分钟",
    #   既指错了方向(C2 早已完成), 也看不出卡在哪个阶段。
    #   这里直接解析 `_pool_phase.log` 的最后一条「阶段N:」行 —— 接力每个阶段入口都 log 一条。
    #   各阶段"正常上限"(分钟): 阶段1 预算 48×600s=8h / 阶段2 预算 4h / 阶段3 秒级 /
    #   阶段4 P1 预算 1500 请求 @2.5s≈1h / 阶段5 P2 同。超上限 → 🔴。
    #   ⚠️ 2026-09-16 实测修正: **阶段4/5 不能用墙钟上限** —— 它们是"循环到积压清零",
    #      一轮 ~72 分钟, 而积压 ~16,000 个 sub / ~68,000 次请求 ≈ **50 小时**才清完,
    #      所以 P1 合理地会跑几十小时。给它们设上限必然长期误报(实测设 180 分钟 → 立刻 🔴)。
    #      阶段4/5 改用**进度判据**(tmp 文件 mtime 陈旧 → 真卡住), 见下面 (B) 那段。
    #      只有 阶段1/2/3 才有"预算"概念, 用墙钟上限。
    # 2026-09-18: 加阶段6 (rules 补齐) —— 预算 = RULES_ROUNDS 片 × ~460 sub/请求,
    #   24 片 ≈ 200s 抓取 + 配对腿(分析/合并) 数分钟; 60 分钟上限只兜"合并腿失控"。
    _STAGE_CAP_MIN = {"1": 540, "2": 300, "3": 60, "6": 90}
    _STAGE_NAME = {"1": "C2 体量回填", "2": "C6 分带轮转", "3": "C2' 新行体检",
                   "4": "P1 浅池达标", "5": "P2 深池(全目录)", "6": "rules 补齐"}
    _pool["stage"] = None
    _pool["stage_age_min"] = None
    try:
        _lg0 = "/opt/vibedollar/_pool_phase.log"
        if os.path.exists(_lg0):
            # 2026-09-16 修: 原用"最后 400 行"窗口 → **会找不到阶段行**。
            #   阶段4/5 每轮都把整轮输出(plan + 逐 sub 的 ✓ 行, 约千行)追加进日志,
            #   实测 3 轮后阶段4 的 banner 已被推到 ~3,000 行之前 → stage=None
            #   (即"新加的观测字段自己瞎了")。
            #   改为**从文件尾部反向分块扫描**(256KB/块), 命中即停 —— 有界,
            #   且不受某阶段的日志追加量影响。
            _last_stage = None
            try:
                _fsz = os.path.getsize(_lg0)
                _tailb = b""
                _pos = _fsz
                with open(_lg0, "rb") as _f0:
                    while _pos > 0 and _last_stage is None:
                        _step = min(262144, _pos)
                        _pos -= _step
                        _f0.seek(_pos)
                        _lines0 = (_f0.read(_step) + _tailb).split(b"\n")
                        _tailb = _lines0[0]      # 可能被块边界切断的首行 → 留给下一轮拼
                        for _lnb in reversed(_lines0[1:]):
                            _m0 = re.match(
                                r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] 阶段(\d)[:：]",
                                _lnb.decode("utf-8", "replace"))
                            if _m0:
                                _last_stage = (_m0.group(2), _m0.group(1))
                                break
            except Exception as _e0b:  # noqa: BLE001
                _pool["stage_err"] = str(_e0b)[:60]
            if _last_stage:
                _sn, _sts = _last_stage
                _pool["stage"] = int(_sn)
                _pool["stage_name"] = _STAGE_NAME.get(_sn, "")
                try:
                    _pool["stage_started"] = _sts
                    _pool["stage_age_min"] = int((time.time() - time.mktime(
                        time.strptime(_sts, "%Y-%m-%d %H:%M:%S"))) // 60)
                except Exception:  # noqa: BLE001
                    pass
                _cap = _STAGE_CAP_MIN.get(_sn)
                _age = _pool.get("stage_age_min")
                if _cap and isinstance(_age, int) and _age > _cap:
                    _pool["status"] = "🔴"
                    _pool["alert"] = (f"阶段{_sn} {_STAGE_NAME.get(_sn,'')} "
                                      f"已运行 {_age} 分钟 (正常上限 {_cap})").strip()
    except Exception as _e0:  # noqa: BLE001
        _pool["stage_err"] = str(_e0)[:60]
    # C2 进度: fetched=1 的行数 + updated_at 新鲜度 (catalog_mark_fetched 维护)
    _c11 = db_conn()
    try:
        _r = _c11.execute(
            "SELECT count(1) FILTER (WHERE COALESCE(fetched,0)=1), count(1), "
            "       count(1) FILTER (WHERE COALESCE(fetched,0)=1 "
            "         AND updated_at >= to_char(now()-interval '1 hour',"
            "                                   'YYYY-MM-DD HH24:MI:SS')), "
            "       COALESCE(max(updated_at), '') "
            "FROM sub_catalog").fetchone()
        _fetched, _total, _last_h, _last_ts = (int(_r[0] or 0), int(_r[1] or 0),
                                               int(_r[2] or 0), str(_r[3] or ""))
        _pool["catalog_total"] = _total
        _pool["catalog_fetched"] = _fetched
        _pool["catalog_remaining"] = max(0, _total - _fetched)
        _pool["catalog_done_pct"] = (round(_fetched * 100.0 / _total, 1)
                                     if _total else 0.0)
        _pool["catalog_fetched_1h"] = _last_h
        _pool["catalog_last_ts"] = _last_ts
        # 2026-09-17 (owner "补"): 进度/量纲/广度/待补 —— 一眼看出"离跑完多远"
        # 2026-10-15: 原先这里还**内嵌**了一个 `(SELECT count(DISTINCT lower(sub))
        #   FROM comment_store)` (实测 58.6–77.3s), 而 §14 库存段又独立算了一遍同样的东西。
        #   现在去掉内嵌, 两处统一走 comment_subs_exact() 的单次结果 (见该函数上方说明:
        #   内部已改为**松散索引扫描**, 16.4s)。
        #   → 列序随之左移一位: _r2[3] 现在是"待补" (_r2[4] 已消失)。
        _r2 = _c11.execute(
            "SELECT count(1) FILTER (WHERE COALESCE(posts_90d,-1) >= 1), "
            "       count(1) FILTER (WHERE COALESCE(posts_90d,-1) >= 1 "
            "                          AND COALESCE(comments_90d,-1) >= 0), "
            "       count(1) FILTER (WHERE COALESCE(comments_90d,-1) >= 0), "
            "       count(1) FILTER (WHERE over18=0 AND (num_posts>=50 OR num_posts<0) "
            "            AND (COALESCE(fetched,0)=0 OR posts_90d IS NULL OR posts_90d<0 "
            "                 OR comments_90d IS NULL OR comments_90d<0)) "
            "FROM sub_catalog").fetchone()
        _pool["plan_subs"] = int(_r2[0] or 0)
        _pool["dims_covered_plan"] = int(_r2[1] or 0)
        _pool["dims_covered_all"] = int(_r2[2] or 0)
        _pool["comment_subs"] = comment_subs_exact(_c11)
        _pool["c2_pending"] = int(_r2[3] or 0)
        _rate1h = max(1, int(_last_h or 0))
        # P3-c (2026-09-18, owner): C2 尾巴 ETA 改**净速率**口径 ——
        #   旧写法 = 待补 ÷ "近 1 小时体检行数" ÷ 24, 那是 C2 **连续在跑**时的瞬时速率;
        #   而接力是 C2→C6→C2'→P1→P2 循环, C2 只占其中一段 → 瞬时速率把 ETA
        #   **低估约 2 倍** (实测 16 批/循环、循环 3~5h、净 ~3,200-3,300 subs/h)。
        #   净速率要跨循环的日志窗口 → 在下面读日志那段算 (c2_net_rate), 这里只留瞬时值作对照。
        _pool["c2_rate_1h"] = int(_last_h or 0)
        _pool["c2_eta_days"] = None      # 由 c2_net_rate 段填 (净速率口径)
        _lv3, _msg3 = corpus_progress_alerts(_pool["plan_subs"],
                                             _pool["dims_covered_plan"],
                                             _pool["comment_subs"])
        if _lv3 == "🔴":
            _pool["status"] = "🔴"
            _pool["alert"] = (str(_pool.get("alert", "")) + " | " + _msg3).strip(" |")
        elif _lv3 == "🟡" and _pool.get("status") != "🔴":
            _pool["status"] = "🟡"
            _pool["alert"] = (str(_pool.get("alert", "")) + " | " + _msg3).strip(" |")
        # 停滞判定: 还有剩余 + 近 2 小时零进展 → 🔴
        _stale_min = -1
        try:
            if _last_ts:
                _stale_min = int((time.time() - time.mktime(
                    time.strptime(_last_ts[:19], "%Y-%m-%d %H:%M:%S"))) // 60)
        except Exception:  # noqa: BLE001
            _stale_min = -1
        _pool["catalog_stale_min"] = _stale_min
        # 2026-09-16 (C): 这条判据是**侧面信号**(看 sub_catalog.updated_at) ——
        #   只有 阶段1/2/3 (C2/C6/C2') 才写 sub_catalog; **阶段4/5 (P1/P2) 根本不写**,
        #   所以那时它必然为真(剩余恒 >0) → P1/P2 每轮超过 2h 就误报一次"停滞"。
        #   2026-09-15 那次误报正是如此: 文案写着"C2 体检停滞"把排查引向 C2, 而 C2 早已完成。
        #   现在**只在真正写 sub_catalog 的阶段启用**, 文案也点明是哪个阶段的信号。
        #   ⚠️ 再加一层: **只在阶段1/3** (C2 体检 / C2' 新行体检) 启用 —— 只有这两段会
        #     调 `catalog_mark_fetched` 推进 `updated_at`。
        #     阶段2 (C6 枚举) 是**插入新行**才动 updated_at, 深游标爬半天没插到新的很正常
        #     → 在阶段2 用这条判据会**误报**(2026-09-16 实测踩到: 报了 290 分钟, 而
        #     relay_log_age_min=0 说明 C6 明明在写日志、在干活)。
        #     阶段2 的正确信号是**分带推进**, 由 §14b (catalog_c6) 覆盖, 不在这里重复。
        _st = _pool.get("stage")
        if (_pool["catalog_remaining"] > 0 and _last_h == 0 and _stale_min > 120
                and _st in (1, 3)):
            _pool["status"] = "🔴"
            _pool["alert"] = (str(_pool.get("alert", "")) +
                              f" | 阶段{_st} {_pool.get('stage_name', '')} 期间 "
                              f"sub_catalog {_stale_min} 分钟无新体检 "
                              f"(剩余 {_pool['catalog_remaining']})").strip(" |")
        elif _pool["catalog_remaining"] > 0:
            if _pool.get("status") != "🔴":      # 别把 A/B 已判的 🔴 覆盖回 ✅
                _pool["status"] = "✅"
        else:
            if _pool.get("status") != "🔴":
                _pool["status"] = "✅"
            _pool["note"] = "P0 体检已全覆盖"
    finally:
        _c11.close()
    # 接力日志新鲜度 (每轮都写 — 阶段切换/轮次/逐 sub 进度)
    try:
        _lg = "/opt/vibedollar/_pool_phase.log"
        if os.path.exists(_lg):
            _age_min = int((time.time() - os.path.getmtime(_lg)) // 60)
            _pool["relay_log_age_min"] = _age_min
            with open(_lg, "r", encoding="utf-8", errors="replace") as _f:
                _tail = _f.readlines()[-3:]
            _pool["relay_last"] = [t.strip()[:110] for t in _tail]
            # 日志 6 小时没动 + 服务 active → 可疑 (阶段1 等 C2 时会每轮写, 不该这么久)
            # 2026-09-16: 加 🔴 守卫 —— 别把 A/B 判出的 🔴 降级成 ⚠️。
            # (另注: 阶段4/5 一整轮都不写主日志, 所以这条在 P1/P2 期间会自然逼近阈值,
            #  但那时 A 早已按"阶段内耗时"给出更准的判断。)
            if _age_min > 360 and _pool.get("status") != "🔴":
                _pool["status"] = "⚠️"
                _pool["alert"] = (str(_pool.get("alert", "")) +
                                  f" | 接力日志 {_age_min} 分钟未更新").strip(" |")
        else:
            _pool["relay_log_age_min"] = -1
    except Exception as _e:  # noqa: BLE001
        _pool["relay_log_err"] = str(_e)[:60]
    # ── 2026-09-16 (B): P1/P2 **子任务成败比** —— 这次真正的信号 ──
    #   2026-09-15 的 P1 坏了 4 小时: `/tmp/_phase_P1.out` 里 **✗3,319 / ✓1**
    #   (shallow_pool_sweep 对 provider 的 int 字段取 len), 而巡检对此**零覆盖** ——
    #   报告只能说"停滞", 分不清"上游慢"还是"代码坏了"(处置完全不同)。
    #   ⚠️ 只在**当前阶段就是 4/5** 时评估: 该文件由接力每轮覆盖写(> 到 tmp),
    #      不在 P1/P2 时读到的是**上一轮的陈旧统计** → 会一直误报(修好之后也一样)。
    _tag = {4: "P1", 5: "P2"}.get(_pool.get("stage"))
    if _tag:
        try:
            _pf = "/tmp/_phase_" + _tag + ".out"
            if os.path.exists(_pf):
                # 2026-09-16: 阶段4/5 的**进度判据** —— 该文件由子进程 stdout 连续写,
                #   所以"mtime 陈旧" = 真的卡住(而不是"跑得久")。这才是 4/5 该看的信号。
                #   (主日志 _pool_phase.log 不行: 它只在**整轮结束**时才 cat 追加。)
                _pf_age = int((time.time() - os.path.getmtime(_pf)) // 60)
                _pool[_tag + "_age_min"] = _pf_age
                if _pf_age > 25:
                    _pool["status"] = "🔴"
                    _pool["alert"] = (str(_pool.get("alert", "")) +
                                      " | " + _tag + " 已 " + str(_pf_age) +
                                      " 分钟无新进度").strip(" | ")
                _ok = _bad = 0
                _last_err = ""
                with open(_pf, "r", encoding="utf-8", errors="replace") as _fp:
                    for _lp in _fp:
                        if "✗" in _lp:
                            _bad += 1
                            _last_err = _lp.strip()[:110]
                        elif "✓" in _lp:
                            _ok += 1
                _pool[_tag + "_ok"] = _ok
                _pool[_tag + "_bad"] = _bad
                _pool[_tag + "_last_err"] = _last_err
                if _bad > 20 and _bad > _ok:
                    _pool["status"] = "🔴"
                    _pool["alert"] = (str(_pool.get("alert", "")) +
                                      " | " + _tag + " 子任务大面积失败 ✗" + str(_bad) +
                                      "/✓" + str(_ok) + ": " + _last_err).strip(" |")
        except Exception as _eb:  # noqa: BLE001
            _pool[_tag + "_err"] = str(_eb)[:60]
    # ── 2026-09-16 (D): 轮转游标推进 + 入库量 (owner: "复核一次游标推进和入库量在巡检中检视") ──
    #   背景: P1/P2 的完成判据 2026-09-16 从"缺口=0"改成"**按 sub 名轮转扫过一遍**"
    #   (缺口口径结构上关不上 —— target 来自 posts_90d 外推, 实测 88% 的取货行是"入库 0",
    #    看守因此空转到 400 轮上限、P2 从未跑过)。判据换了之后, §11 原有信号就答不了
    #   "**还在推进吗 / 到底入库了多少**":
    #     · /tmp/_phase_P*.out 的 mtime 只说明子进程在写输出 —— P1 那种"取货在跑、
    #       一条没进库"的空转, 光看 mtime 会**一直是绿的**;
    #     · 主日志要等整轮结束才 cat 追加, 看不见轮内进度。
    #   所以直接读游标负载里的**观测字段**(shallow_pool_sweep --sweep-round 每轮写):
    #     rounds    已完成的遍数 —— **单调递增 = 推进的铁证** (只增不减)
    #     at        上次保存时刻 → 距今 = 上一轮跑了多久
    #     subs_last 上一轮处理的 sub 数 (与计划数比 = 进度)
    #     new_last  上一轮**入库总条数** —— 取货在跑却整轮 0 = 空转
    #   另给两个 DB/文件口径的入库量, 与游标互相印证:
    #     · P1/P2 本轮**文件口径**入库 (直接求和 /tmp/_phase_*.out 里的 "入库 N")
    #     · 全库**入库速率** (pg_stat_user_tables.n_tup_ins 增量 ÷ 与上轮巡检的间隔;
    #       走共享内存, 零成本 —— 绝不 SELECT COUNT(*) post_store, 那是 640 万行全表扫)
    _pool["sweep_cursor"] = {}
    _pool["ingest"] = {}
    try:
        _c11d = db_conn()
        try:
            _crow = _c11d.execute(
                "SELECT key, value FROM pd_cursor WHERE key LIKE 'sweep_cur:%'").fetchall()
        finally:
            _c11d.close()
        for _kc, _vc in _crow:
            try:
                _dc = json.loads(_vc or "{}")
                if not isinstance(_dc, dict):
                    _dc = {}
            except Exception:  # noqa: BLE001 — 脏负载不拖垮巡检
                _dc = {}
            _at = str(_dc.get("at") or "")
            _age = -1
            try:
                if _at:
                    _age = int((time.time() - time.mktime(
                        time.strptime(_at[:19], "%Y-%m-%d %H:%M:%S"))) // 60)
            except Exception:  # noqa: BLE001
                _age = -1
            _key_short = str(_kc).replace("sweep_cur:", "")
            _pool["sweep_cursor"][_key_short] = {
                "cur": str(_dc.get("cur") or ""),
                "fail": len(_dc.get("fail") or {}),
                # 2026-09-16: 区分"**旧格式负载**"与"真的是 0" —— 观测字段是本次才加的,
                #   升级后第一轮落盘的仍是旧负载 {cur, fail}。若照直渲染, 报告会写
                #   "上轮 0 sub / 入库 0 条" —— 看着像空转, 实际只是字段还没写进来
                #   (实测: 15:01 P2 第一轮落盘就是这种, 而那一轮真入库近 10 万条评论)。
                "obs": ("rounds" in _dc or "at" in _dc),
                "rounds": int(_dc.get("rounds") or 0),
                "subs_last": int(_dc.get("subs_last") or 0),
                "new_last": int(_dc.get("new_last") or 0),
                "at": _at, "at_age_min": _age}
            # 推进判据: **多久没有任何一个 sub 完成**。
            #   2026-09-16 (owner "做" 断点续扫) 后 at = 上次有 sub 完成的时刻 ——
            #   游标改成每完成一个 sub 就落盘, 所以这条比原来("上一轮是否结束")更灵敏,
            #   也更贴切: 真卡住时它会静默; 正常时 P2 每个 sub 几秒~2 分钟就刷一次。
        #   阈值给足 (单 sub 最坏 ~40 页 × 2.5s + 422 退避 ≈ 10 分钟, 取 45/150)。
        #   ⚠️ 只判**当前阶段对应模式**那条游标 (见 sweep_cursor_stall 的注释)。
        _warn = sweep_cursor_stall(_pool.get("sweep_cursor") or {},
                                   _pool.get("stage") or 0, _tag or "")
        if _warn:
            _pool["status"] = "🔴"
            _pool["alert"] = (str(_pool.get("alert", "")) + " | " + _warn).strip(" |")
        # 上游错误率 + 取货节奏档位 (2026-09-17 吞吐稿 §3 的观测面):
        #   放开采货节奏后必须能**看见**上游的容忍边界, 否则"提速"是盲开。
        #   分子分母同取自接力日志尾部 1 MB (比值与窗口长度无关; 日志行没有统一时间戳,
        #   所以按字节窗口而不是按小时切)。
        _up_req = _up_429 = _up_422 = 0
        _txt = ""       # 尾部 1 MB (上游错误率用) —— 先初始化, 免得日志缺失时后续 NameError
        try:
            _lp = "/opt/vibedollar/_pool_phase.log"
            if os.path.exists(_lp):
                _sz = os.path.getsize(_lp)
                with open(_lp, "rb") as _lf:
                    if _sz > 1048576:
                        _lf.seek(_sz - 1048576)
                        _lf.readline()          # 丢掉可能被切断的首行
                    _txt = _lf.read().decode("utf-8", "replace")
                _up_req = sum(int(_x) for _x in re.findall(r"请求 (\d+) / 完成", _txt))
                _up_req += sum(int(_x) for _x in re.findall(r"请求≈(\d+)", _txt))
                _up_429 = _txt.count("HTTP 429")
                _up_422 = _txt.count("HTTP 422")
                # ── P3-a/c: 这两条要**跨接力循环**的窗口 ──────────────────────
                #   1 MB 尾巴只够近几小时, 而一个循环 3~5h、阶段2(C6) 的收尾行在循环**开头**
                #   → 单独多读一段尾部 (16 MB, 只读尾不读整文件)。
                _wsz = os.path.getsize(_lp)
                with open(_lp, "rb") as _lf2:
                    if _wsz > 16 * 1048576:
                        _lf2.seek(_wsz - 16 * 1048576)
                        _lf2.readline()
                    _txtw = _lf2.read().decode("utf-8", "replace")
                # P3-a: 阶段2 最后一次收尾的归因 (预算到点 / 一遍试完全部 stale 带 / …)
                _pool["c6_end_reason"] = c6_end_reason(_txtw)
                # P3-c: 每个循环起点的「阶段1 尾巴切片: 全表待补 N」→ 相邻两个 = 一整个
                #   循环的净推进; 这才是 ETA 该用的速率。
                _cyc = []
                for _mc in re.finditer(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] "
                                       r"阶段1 尾巴切片: 全表待补 (\d+)", _txtw):
                    try:
                        _cyc.append((time.mktime(time.strptime(
                            _mc.group(1), "%Y-%m-%d %H:%M:%S")), int(_mc.group(2))))
                    except Exception:  # noqa: BLE001 — 脏行跳过
                        pass
                _pool["c2_cycles_seen"] = len(_cyc)
                _net = c2_net_rate(_cyc)
                _pool["c2_net_rate"] = _net["rate"]
                _pool["c2_net_basis"] = _net["basis"]
                _pool["c2_net_span_h"] = _net["span_h"]
                _pool["c2_eta_days"] = c2_eta_days(_pool.get("c2_pending"), _net["rate"])
                # 对照值 (只观测): 旧"连续跑"口径 —— 用它就能看出低估了多少倍
                _pool["c2_eta_days_cont"] = (
                    round(_pool["c2_pending"] / float(_rate1h) / 24.0, 1)
                    if _pool.get("c2_pending") else None)
        except Exception as _eu:  # noqa: BLE001
            _pool["upstream_err"] = str(_eu)[:60]
        _pool["upstream"] = {
            "req": _up_req, "e429": _up_429, "e422": _up_422,
            "ratio": (round((_up_429 + _up_422) / _up_req, 4) if _up_req else None)}
        # 当前节奏 (看守自己写进日志: '取货节奏: --min-interval 0.5s' / 降档 / 升档 三类行) →
        #   取**最后一条**, 这样报告显示的是真实在跑的档位 (A2 后最快档是 0.5s)。
        #   为什么从日志读而不是读脚本: 不想为了一个显示值再重启一次接力。
        _ivs = re.findall(r"取货节奏[^:]*: --min-interval ([0-9.]+)s", _txt)
        # B1/B2-a 的效果数 (取自接力日志尾部; 都是"上轮"的值)
        _b1 = re.findall(r"补量纲 (\d+)", _txt)
        _b2 = re.findall(r"跳过 (\d+) 个[^\n]*缺口", _txt)
        _pool["b1_filled"] = int(_b1[-1]) if _b1 else 0
        _pool["b2a_skipped"] = int(_b2[-1]) if _b2 else 0
        _pool["rate_iv"] = _ivs[-1] if _ivs else ""
        _lv, _msg = upstream_error_level(_up_req, _up_429, _up_422)
        if _lv == "🔴":
            _pool["status"] = "🔴"
            _pool["alert"] = (str(_pool.get("alert", "")) + " | " + _msg).strip(" |")
        elif _lv == "🟡" and _pool.get("status") != "🔴":
            _pool["status"] = "🟡"
            _pool["alert"] = (str(_pool.get("alert", "")) + " | " + _msg).strip(" |")
        try:
            with open("/opt/vibedollar/_fetch_rate.step", encoding="utf-8") as _rf:
                _pool["rate_step"] = int((_rf.read() or "0").strip() or 0)
        except Exception:  # noqa: BLE001 — 还没落盘 = 第 0 档
            _pool["rate_step"] = 0
    except Exception as _ed:  # noqa: BLE001
        _pool["sweep_cursor_err"] = str(_ed)[:60]
    # 配置漂移守卫: 阶段4/5 却没传 --sweep-round (= 该模式的游标不存在) → 会退回
    #   "空转到轮次上限" (这正是 P2 被饿死 2 小时的那个形态)。
    #   ⚠️ 必须按**当前阶段对应的模式**判, 不能只看"有没有任何游标": P1 跑完会留下
    #      sweep_cur:hot:posts, 拿它当"有游标"会让本守卫对阶段5 永远失效。
    #      (2026-09-16 实测踩到: 阶段5 已 12 分钟, 报告里只有 P1 那条 posts 游标。)
    #   P2 首轮要 ~60 分钟才写第一次游标 → 给 120 分钟宽限, 免得开局就误报;
    #   超 120 分钟仍没有, 要么没传 --sweep-round, 要么这一轮远超预算还没结束 —— 两种都该看。
    try:
        _stg = _pool.get("stage")
        _sag = _pool.get("stage_age_min")
        _want_mode = {4: (":posts",), 5: (":both", ":comments")}.get(_stg or 0, ())
        if _want_mode and isinstance(_sag, int) and _sag > 120:
            _has = any(str(_k).endswith(_want_mode)
                       for _k in (_pool.get("sweep_cursor") or {}))
            if not _has:
                _pool["status"] = "🔴"
                _pool["alert"] = (str(_pool.get("alert", "")) +
                                  f" | 阶段{_stg} 已 {_sag} 分钟但仍无对应的轮转游标"
                                  f" (期望 *{'/'.join(_want_mode)}) —— 看守可能没传"
                                  " --sweep-round, 或该轮远超预算未结束").strip(" |")
    except Exception:  # noqa: BLE001
        pass
    # 文件口径入库量 (P1/P2 当前轮) —— 只在阶段 4/5 有意义 (tmp 文件是每轮覆盖写)
    try:
        if _tag:
            _pfi = "/tmp/_phase_" + _tag + ".out"
            if os.path.exists(_pfi):
                _sum_new = 0
                with open(_pfi, "r", encoding="utf-8", errors="replace") as _fi:
                    for _li in _fi:
                        _mi = re.search(r"入库\s*(\d+)", _li)
                        if _mi:
                            _sum_new += int(_mi.group(1))
                _pool["ingest"][_tag + "_round_new"] = _sum_new
                _okn = int(_pool.get(_tag + "_ok") or 0)
                # 取货成功 ≥20 次却整轮 0 入库 = 空转 (P1 那个形态; 不是"上游慢")
                if _okn >= 20 and _sum_new == 0:
                    if _pool.get("status") != "🔴":
                        _pool["status"] = "🟡"
                    _pool["alert"] = (str(_pool.get("alert", "")) +
                                      f" | {_tag} 已成功取货 {_okn} 次但**本轮入库 0 条**"
                                      " (空转: 取回的全是库内已有)").strip(" |")
    except Exception as _ei:  # noqa: BLE001
        _pool["ingest_err"] = str(_ei)[:60]
    # 全库入库速率: n_tup_ins 增量 (快照文件; 共享内存计数, 不扫表)
    try:
        _c11e = db_conn()
        try:
            _ir = _c11e.execute(
                "SELECT relname, n_tup_ins FROM pg_stat_user_tables "
                "WHERE relname IN ('post_store','comment_store')").fetchall()
        finally:
            _c11e.close()
        _snap = "/tmp/_ops_ingest_snap.json"
        _prev = {}
        try:
            with open(_snap, "r", encoding="utf-8") as _fsp:
                _prev = json.load(_fsp) or {}
        except Exception:  # noqa: BLE001 — 首次/被清理 → 无增量, 只报累计
            _prev = {}
        _cur_snap = {"at": time.strftime("%Y-%m-%d %H:%M:%S")}
        for _rn, _tin in _ir:
            _tv = int(_tin or 0)
            _cur_snap[_rn] = _tv
            _pv = _prev.get(_rn)
            if isinstance(_pv, int) and _tv >= _pv:
                _gap_min = -1
                try:
                    _gap_min = int((time.time() - time.mktime(time.strptime(
                        str(_prev.get("at"))[:19], "%Y-%m-%d %H:%M:%S"))) // 60)
                except Exception:  # noqa: BLE001
                    _gap_min = -1
                _pool["ingest"][_rn + "_new"] = _tv - _pv
                # 速率只在**窗口够长**时才给: 巡检跑密了 (手搓/刚部署过) 窗口可能只有
                # 1 分钟 → 外推成 "204600/h" 这种吓人数字 (上线首日实测踩到)。
                # <20 分钟只报增量, 连窗口一起报出去, 让人自己判断。
                _pool["ingest"]["gap_min"] = _gap_min
                if _gap_min >= 20:
                    _pool["ingest"][_rn + "_per_h"] = int(
                        round((_tv - _pv) * 60.0 / _gap_min))
        _pool["ingest"]["snap_at"] = _cur_snap["at"]
        try:
            with open(_snap, "w", encoding="utf-8") as _fsw:
                json.dump(_cur_snap, _fsw)
        except Exception:  # noqa: BLE001 — 写不了快照只影响"增量", 不影响本次读数
            pass
    except Exception as _ee:  # noqa: BLE001
        _pool["ingest_snap_err"] = str(_ee)[:60]
    # 限流冷却状态: 近期 429 次数 (接力日志里带 429/冷却 行)
    try:
        _n429 = sh("grep -c '429' /opt/vibedollar/_pool_phase.log 2>/dev/null") or "0"
        _pool["rl_lines_total"] = int(str(_n429).strip() or 0)
    except Exception:  # noqa: BLE001
        pass
    OUT["pool"] = _pool
except Exception as e:
    OUT["pool"] = {"status": "⚠️", "err": str(e)[:80]}

# 14. 语料库健康 (post_store / comment_store) — 2026-09-13 owner 定调
#   "我们所有服务根基是 post_store 和 comment_store 的数据健康, 务必确保这一点"
#   巡检原先只有 post_store 的"行数 + tsv NULL", **comment_store 完全没有** →
#   两件事都没被发现: ① 评论语料自 09-10 停更 3 天 (线索枯竭);
#   ② 09-13 一条清理 DELETE 持 RowExclusive 4.5h + 排队 DDL → post_store
#      **连读都拿不到锁** (停产 4h+), 巡检完全无感。
#   本段补五类判定: 新鲜度 / 锁与长事务 / 清理是否跑过 / 锚点刷新 / 完整性。
#   成本约束: 巡检 SSH 超时 90s → 只对 comment_store (10 万级) 全表聚合;
#   post_store (220 万) 只用既有 count(*) 与 pg_stat_user_tables (共享内存)。
def _age_h(ts_val) -> float:
    """时间值 (字符串/datetime) → 距今小时数 (-1 = 空/解析失败)。"""
    if not ts_val:
        return -1.0
    try:
        _s = str(ts_val)[:19]
        return round((time.time() - time.mktime(
            time.strptime(_s, "%Y-%m-%d %H:%M:%S"))) / 3600, 1)
    except Exception:  # noqa: BLE001
        return -1.0


try:
    _sv = {"status": "✅", "alerts": []}

    def _sa(_lvl, _msg):
        _sv["alerts"].append({"level": _lvl, "msg": _msg})
        if _lvl == "🔴":
            _sv["status"] = "🔴"
        elif _lvl == "🟡" and _sv["status"] != "🔴":
            _sv["status"] = "🟡"

    c14 = db_conn()
    try:
        # 行数 / 完整性 (post_store 复用 §3 计数与 §10 tsv 扫描 — 不重复扫大表)
        _sv["post_rows"] = OUT["data"].get("post_store")
        _sv["post_store_est"] = bool(OUT["data"].get("post_store_est"))
        # §3.42 后续: **精确**库存/覆盖/时间基准来自每日腿 (run_log event='store_metrics') ——
        #   上面那些是巡检现场能负担的估算/抽样; 精确值每天算一次, 这里读缓存 + 标计算时刻,
        #   超过 26h 没更新就 🟡 (报告里继续用估算值, 但明说它过期了)。
        try:
            # 2026-10-15: **取 14 天历史** (原先只取最新一条) —— 供下面 C2 段算**逐日净变化**。
            #   判据 (owner 定调): 连续每天净减 = 问题; 上下浮动 = 稳态 ⇒ 必须有序列才能判。
            _smrs = c14.execute(
                "SELECT ts, detail FROM run_log WHERE event='store_metrics' AND ok=1 "
                "ORDER BY id DESC LIMIT 14").fetchall()
            _hist = []
            for _r0, _r1 in _smrs:
                _m1 = dict(re.findall(r"([a-z_]+)=([\w.\-]+)", str(_r1 or "")))
                _hist.append({"date": str(_r0)[:10],
                              "comment_rows": int(_m1.get("comment_rows") or 0),
                              "post_rows": int(_m1.get("post_rows") or 0)})
            _sv["store_metrics_hist"] = _hist
            _smr = (_smrs[0] if _smrs else None)
            if _smr:
                _sts, _sdet = str(_smr[0]), str(_smr[1] or "")
                _smd = dict(re.findall(r"([a-z_]+)=([\w.\-]+)", _sdet))
                _sv["store_metrics_at"] = _sts[:16]
                _sv["store_metrics_age_h"] = _age_h(_sts)
                _sv["comment_rows_exact"] = int(_smd.get("comment_rows") or 0)
                _sv["comment_subs_exact"] = int(_smd.get("subs") or 0)
                _sv["post_rows_exact"] = int(_smd.get("post_rows") or 0)
                _sv["comment_created_zero_pct_exact"] = _smd.get("pct")
                # ⚠️ 不能写 (age or 999) > 26 —— age=0.0 是 falsy, 会立刻误报"已 0.0h 未更新"
                _age = _sv.get("store_metrics_age_h")
                _sv["store_metrics_stale"] = bool(_age is None or float(_age) > 26)
                if _sv["store_metrics_stale"]:
                    _sa("🟡", "库存精确值已 %sh 未更新 (每日腿 store_metrics 没跑) —— "
                              "报告里的估算/抽样值仍在, 但精确值过期"
                        % _sv.get("store_metrics_age_h"))
        except Exception as e:  # noqa: BLE001
            _sv["store_metrics_err"] = str(e)[:80]
        _sv["post_tsv_null"] = (OUT.get("integrity") or {}).get("tsv_null")
        _sv["comment_rows"] = int(
            c14.execute("SELECT COUNT(*) FROM comment_store").fetchone()[0] or 0)
        # §3.42 修正: 这里**保持精确口径** dist=lower(sub) 的去重计数。
        #   我先试过用 pg_stats 的 n_distinct 估算, 但它给的是**大小写敏感**的 distinct
        #   (12,736 vs 精确的 35,494) —— 换口径比慢更糟。
        # 2026-10-15: `COUNT(DISTINCT lower(sub))` 实测 **58.6–77.3s** (20.09M 行; §3.42
        #   记的 32.3s 已随数据量涨 2~3 倍, 且 work_mem=4MB → 排序落盘 652MB);
        #   而 §11 (C2 进度) 也用同一个值 → 改为**两处共用一次结果**, 且内部换成
        #   **松散索引扫描** (16.4s, 口径逐字不变) —— 见 comment_subs_exact 上方说明。
        _sv["comment_subs"] = comment_subs_exact(c14)
        # 新鲜度 (comment_store 10 万级 → 全表聚合可接受)
        _last = c14.execute("SELECT MAX(fetched_at) FROM comment_store").fetchone()[0]
        _sv["comment_last_fetch"] = str(_last or "")
        _sv["comment_age_h"] = _age_h(_last)
        _h24 = time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(time.time() - 86400))
        _sv["comment_new_24h"] = int(c14.execute(
            "SELECT COUNT(*) FROM comment_store WHERE fetched_at >= %s",
            (_h24,)).fetchone()[0] or 0)
        _sv["comment_matched"] = int(c14.execute(
            "SELECT COUNT(*) FROM comment_store "
            "WHERE COALESCE(matched_at,'') <> ''").fetchone()[0] or 0)
        # ── P3-b (2026-09-18): 评论 created_utc=0 的**占比** ────────────────────
        #   P2 已把读路径统一兜底 (post_store.comment_ts_expr) —— 兜底让**判定**不算错,
        #   但存量 0 本身仍是数据质量指标: 回填是**被动**发生的 (只随取货命中这些行),
        #   占比降不下去 = 取货面还没覆盖到它们, 或 upsert 又在丢时间。
        #   ⚠️ 这里**刻意读原始列** (兜底后就不存在 0 了, 指标要的就是它) ——
        #      tests/test_comment_ts_fallback.py 的静态守卫把它列在白名单里 (带理由)。
        #   成本: comment_store 50 万级全表 COUNT() FILTER, 巡检 SSH 预算 90s 内可接受
        #   (同段本来就有 COUNT(*)/COUNT(DISTINCT)/MAX(fetched_at) 三条全表聚合)。
        # §3.42: 这条 FILTER+COUNT 实测 **26.2s**。它是**占比**指标 (时间基准覆盖率),
        #   占比用 1% 抽样足够准, 且把 26s 压到 <1s; 抽样口径标在回执里
        #   (`comment_created_zero_sampled`), 报告写 "1% 抽样"。
        _cz = c14.execute(
            "SELECT COUNT(*) FILTER (WHERE COALESCE(created_utc,0)=0), COUNT(*) "
            "FROM comment_store TABLESAMPLE SYSTEM (1)").fetchone()
        _sv["comment_created_zero"] = int(_cz[0] or 0)
        _sv["comment_created_total"] = int(_cz[1] or 0)
        _sv["comment_created_zero_sampled"] = 1
        _sv["comment_created_zero_pct"] = (round(_cz[0] * 100.0 / _cz[1], 2)
                                           if _cz[1] else None)
        _lvc, _mvc = comment_created_zero_level(_sv["comment_created_zero"],
                                                _sv["comment_created_total"])
        _sv["comment_created_zero_level"] = _lvc
        _sv["comment_created_zero_msg"] = _mvc
        if _lvc:
            _sa(_lvc, _mvc)
        # ── P2 (2026-09-19 owner 拍板): 评论**候选**里 bot/样板正文占比 ──────────
        #   修前实测 8.2% (652/7,947) —— 这些候选被交付给客户白花评分精力。
        #   分子分母都只看**可交付**候选 (已标记不可交付的存量不算) —— 指标要回答
        #   "现在池子里还会不会漏 bot", 不是"历史上有多少"。判定与入库侧同源
        #   (comment_lead_bot_predicate 从 comment_guard 常量表生成)。
        #   成本: lead_pool(7,947 条评论候选) ⋈ comment_store(comment_id 主键) —— 有界。
        try:
            _bp, _bargs = comment_lead_bot_predicate()
            _bq = c14.execute(
                "SELECT COUNT(*), COUNT(*) FILTER (WHERE " + _bp + ") "
                "FROM lead_pool lp JOIN comment_store cs "
                "  ON cs.comment_id = lp.comment_id "
                "WHERE lp.kw_type='comment' "
                "AND COALESCE(lp.nondeliverable_reason,'')=''", tuple(_bargs)).fetchone()
            _sv["comment_lead_total"] = int(_bq[0] or 0)
            _sv["comment_lead_bot"] = int(_bq[1] or 0)
            _sv["comment_lead_bot_pct"] = (round(_bq[1] * 100.0 / _bq[0], 2)
                                           if _bq[0] else None)
            _lvb, _mvb = comment_lead_bot_level(_bq[1], _bq[0])
            _sv["comment_lead_bot_level"] = _lvb
            _sv["comment_lead_bot_msg"] = _mvb
            if _lvb:
                _sa(_lvb, _mvb)
        except Exception as _be:  # noqa: BLE001 — 指标失败不影响巡检主体
            _sv["comment_lead_bot_msg"] = "占比判定不可用: %s" % (str(_be)[:80],)
        # 锚点陈旧度 (订阅清单 ∪ 池内) — 评论刷新的覆盖目标
        # ⚠️ 2026-10-15 改写: 原写法先 `GROUP BY` **整张** comment_store 求出**所有** sub 的
        #   MAX(fetched_at) (实测 57,463 组 / Parallel Seq Scan 20.09M 行 / **29.5s**), 再与
        #   anchor 做 LEFT JOIN —— 而 **anchor 只有 246 个** ⇒ 为 246 个目标扫了 2009 万行,
        #   浪费 233 倍。
        #   改成**按 anchor 定向探测**: anchor 只有 246 行 → 嵌套循环, 每个 anchor 走
        #   `idx_comment_sub_lower` 取 max(fetched_at) / 探有无行。实测 **29.5s → 9ms**。
        # 等价性 (实测两侧均 `246 / 陈旧 21`, 逐字相同):
        #   原判据 `l.s IS NULL OR l.f < cutoff`:
        #     · `l.s IS NULL` ⟺ 该 sub 在 comment_store **一行都没有**
        #     · `l.f` = MAX(fetched_at); 无行或**全为 NULL** 时 l.f 为 NULL → 比较得 NULL → FILTER 假
        #   新判据 `NOT has_row OR m < cutoff`: has_row 用 **EXISTS**(不是 count(*), 那会扫整段),
        #     m 为 NULL 时比较同样得 NULL → FILTER 同样假。**两侧同构**。
        #   ⚠️ 刻意不用更短的 `NOT EXISTS(有 fetched_at >= cutoff 的行)`: 那种写法在
        #      "有行但 fetched_at 全为 NULL" 时会判成**陈旧**, 与原口径相反 (当前实测 0 行属该
        #      情形, 但写成等价形式就不必依赖这个偶然事实)。
        _anc = c14.execute(
            "WITH anchor AS ("
            "  SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl "
            "  JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active' "
            "  UNION SELECT lower(sub) FROM sub_monitor WHERE status='active') "
            "SELECT COUNT(*), COUNT(*) FILTER (WHERE NOT t.has_row "
            "  OR t.m::timestamp < now() - interval '3 day') "
            "FROM (SELECT a.s, "
            "        EXISTS (SELECT 1 FROM comment_store c WHERE lower(c.sub)=a.s) AS has_row, "
            "        (SELECT max(c.fetched_at) FROM comment_store c WHERE lower(c.sub)=a.s) AS m "
            "      FROM anchor a) t").fetchone()
        _sv["anchor_total"] = int((_anc or [0, 0])[0] or 0)
        _sv["anchor_stale"] = int((_anc or [0, 0])[1] or 0)
        # 锁 / 长事务 — 09-13 语料库停产事故的直接检测器
        _sv["lock_waiters"] = int(c14.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE wait_event_type='Lock'").fetchone()[0] or 0)
        _sv["longest_xact_s"] = int(float(c14.execute(
            "SELECT COALESCE(MAX(EXTRACT(epoch FROM now()-xact_start)),0) "
            "FROM pg_stat_activity WHERE xact_start IS NOT NULL").fetchone()[0] or 0))
        # 清理健康: cleanup_expired 收尾会 ANALYZE post_store → 统计过旧 = 清理没跑
        _st = c14.execute(
            "SELECT COALESCE(to_char(GREATEST(last_vacuum,last_autovacuum),"
            "'MM-DD HH24:MI'),'-'), "
            "COALESCE(GREATEST(last_analyze,last_autoanalyze),NULL), "
            "n_live_tup, n_dead_tup FROM pg_stat_user_tables "
            "WHERE relname='post_store'").fetchone()
        if _st:
            _sv["post_live_tup"] = int(_st[2] or 0)
            _sv["post_dead_tup"] = int(_st[3] or 0)
            _sv["post_last_vacuum"] = str(_st[0])
            _sv["post_analyze_age_h"] = _age_h(_st[1])
        # ── 2026-09-17 (owner "同意"): 语料**保留/清理**的四个判据 ──
        #  口径与阈值见 scripts/ops/store_alerts.py (纯函数, tests/test_store_alerts.py 守着)。
        #  A. 死元组比例 (帖 + 评; 评论侧此前**完全没采**)
        _stc = c14.execute(
            "SELECT n_live_tup, n_dead_tup FROM pg_stat_user_tables "
            "WHERE relname='comment_store'").fetchone()
        if _stc:
            _sv["comment_live_tup"] = int(_stc[0] or 0)
            _sv["comment_dead_tup"] = int(_stc[1] or 0)
        #    当前有没有 autovacuum worker 在跑 (PG<13 无 relid → 看 query 文本)
        _sv["av_workers"] = [str(r[0] or "")[:40] for r in c14.execute(
            "SELECT query FROM pg_stat_activity "
            "WHERE backend_type='autovacuum worker'").fetchall()]
        #  B. 水位 ÷ 政策天花板 (Σ每 sub 档位帽; 常量**从 post_store 取**, 不另写一套)
        try:
            from vibedollar_v2.pipeline import post_store as _PS
            _b100, _c100 = int(_PS.SUB_BAND_100K), int(_PS.SUB_CAP_100K)
            _b20, _c20 = int(_PS.SUB_BAND_20K), int(_PS.SUB_CAP_20K)
            _cs, _cd = int(_PS.SHALLOW_KEEP_TOP), int(_PS.DEEP_KEEP_TOP)
            _caps_src = "post_store"
        except Exception as _pe:  # noqa: BLE001 — 常量取不到也要出数, 但**标注来源**
            _b100, _c100, _b20, _c20, _cs, _cd = 100_000, 800, 20_000, 1_500, 300, 30_000
            _caps_src = "fallback(%s)" % str(_pe)[:30]
        _ceil = int(c14.execute(
            "SELECT (SELECT COUNT(*) FROM sub_reserve WHERE tier='deep') * %s + COALESCE(("
            "  SELECT SUM(CASE WHEN COALESCE(c.subscribers,0) >= %s THEN %s "
            "                  WHEN COALESCE(c.subscribers,0) >= %s THEN %s ELSE %s END) "
            "  FROM sub_catalog c "
            "  WHERE COALESCE(c.posts_90d,0) > 0 AND COALESCE(c.display_name,'') <> '' "
            "    AND LOWER(btrim(regexp_replace(c.display_name,'^/?r/','','i'))) "
            "        NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')), 0)",
            (_cd, _b100, _c100, _b20, _c20, _cs)).fetchone()[0] or 0)
        _sv["ceiling_rows"] = _ceil
        _sv["caps_src"] = _caps_src
        _sv["post_water_rows"] = int(_sv.get("post_live_tup") or 0)
        _sv["comment_water_rows"] = int(_sv.get("comment_rows") or 0)
        if _ceil > 0:
            _sv["water_pct_post"] = round(100.0 * _sv["post_water_rows"] / _ceil, 1)
            _sv["water_pct_comment"] = round(100.0 * _sv["comment_water_rows"] / _ceil, 1)
        #  C. 清理删除量趋势 (run_daily 把 cleanup_post/cleanup_comment 写进 daily detail)
        _cdays = []
        for _ts, _det in c14.execute(
                "SELECT ts, COALESCE(detail,'') FROM run_log WHERE event='daily' "
                "ORDER BY id DESC LIMIT 7").fetchall():
            _mm = re.search(r"cleanup_post=(\d+)\s+cleanup_comment=(\d+)", _det or "")
            if _mm:
                _cdays.append({"ts": str(_ts), "post": int(_mm.group(1)),
                               "comment": int(_mm.group(2))})
        _sv["cleanup_days"] = _cdays
        _sv["cleanup_last"] = _cdays[0] if _cdays else None
        #  C2 (2026-10-15 owner 定调): **逐日净变化** —— 主判据从"单日删除量多大"改成
        #     "**方向是否连续**": 连续每天净减 = 问题; 上下浮动 = 稳态。
        #     口径: Δ = 当日行数 − 前一日行数 (两个相邻 `store_metrics` **精确值**之差);
        #     **取货量 (gross) = 删除量 + Δ** —— 自洽, 且完全不依赖 `fetched_at`
        #     (那量的是"幸存者": 取货后又被 rank-cap 删掉的不算; 实测 post 两口径差 6.7×)。
        _hist = _sv.get("store_metrics_hist") or []
        _net = []
        for _i, _d in enumerate(_hist):
            if _i + 1 >= len(_hist):
                break                       # 最早那天没有"前一天", 算不出 Δ
            _p = _hist[_i + 1]
            _o = next((c for c in _cdays if c["ts"][:10] == _d["date"]), None)
            if not _o:
                continue                    # 缺了 cleanup 记录就不造数 (宁可少一天)
            _net.append({"date": _d["date"],
                         "post": int(_d["post_rows"]) - int(_p["post_rows"]),
                         "comment": int(_d["comment_rows"]) - int(_p["comment_rows"]),
                         "post_out": int(_o["post"]), "comment_out": int(_o["comment"])})
        _sv["net_days"] = _net
        if _net:
            _n0 = _net[0]
            _sv["intake_24h"] = ((_n0["post_out"] + _n0["post"])
                                 + (_n0["comment_out"] + _n0["comment"]))
        #  D. 抽样"超窗未清" (取 posts_90d 最大的 20 个 sub, 走 idx_post_sub_lower 索引)
        _tops = [str(r[0]) for r in c14.execute(
            "SELECT LOWER(btrim(regexp_replace(display_name,'^/?r/','','i'))) AS s "
            "FROM sub_catalog WHERE COALESCE(posts_90d,0) > 0 "
            "  AND COALESCE(display_name,'') <> '' ORDER BY posts_90d DESC LIMIT 20").fetchall()
            if r[0]]
        _cut30 = int(time.time()) - 30 * 86400
        _ov = 0
        for _s in _tops:
            _ov += int(c14.execute(
                "SELECT COUNT(*) FROM post_store p WHERE LOWER(p.sub)=%s AND p.created_utc < %s "
                "AND LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep') "
                "AND NOT EXISTS (SELECT 1 FROM delivered_log d WHERE d.post_id=p.post_id "
                "                AND COALESCE(d.post_id,'') <> '')",
                (_s, _cut30)).fetchone()[0] or 0)
        _sv["over_window_sampled"] = _ov
        _sv["over_window_subs"] = len(_tops)
        # 锚点刷新最近一次 (run_log 按 id 倒序走主键 — 不扫全表)
        _cr = c14.execute(
            "SELECT ts, detail FROM run_log WHERE event='comment_refresh' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        if _cr:
            _sv["comment_refresh_last"] = str(_cr[0])
            _sv["comment_refresh_age_h"] = _age_h(_cr[0])
            _sv["comment_refresh_detail"] = str(_cr[1] or "")[:90]
    finally:
        c14.close()

    # ── 判定 (阈值口径见 §14 注释) ──
    _ca = _sv.get("comment_age_h", -1)
    if _ca is None or _ca < 0:
        _sa("🟡", "comment_store 无数据或时间异常")
    elif _ca > 72:
        _sa("🔴", f"评论语料停增 {_ca}h (>72h) — 评论线索枯竭")
    elif _ca > 36:
        _sa("🟡", f"评论语料 {_ca}h 未更新")
    if (_sv.get("comment_new_24h") or 0) == 0 and (_ca or 0) > 36:
        _sa("🟡", "评论 24h 零新增")
    _lw = _sv.get("lock_waiters") or 0
    if _lw:
        _sa("🔴", f"{_lw} 个 backend 在等锁 — 语料库停产风险 (查 pg_stat_activity)")
    _lx = _sv.get("longest_xact_s") or 0
    if _lx > 1800:
        _sa("🔴", f"最长事务 {round(_lx / 60)} 分钟 (>30min) — 持锁, DDL/读可能排队")
    elif _lx > 600:
        _sa("🟡", f"最长事务 {round(_lx / 60)} 分钟 (>10min)")
    _tn = _sv.get("post_tsv_null")
    if isinstance(_tn, int) and _tn > 0:
        _sa("🟡", f"post_store tsv NULL {_tn} 行 (生成列异常)")
    _aa = _sv.get("post_analyze_age_h", -1)
    if isinstance(_aa, (int, float)) and _aa > 26:
        _sa("🟡", f"post_store 统计 {_aa}h 未更新 — 清理/ANALYZE 可能没跑")
    # 2026-09-17: 语料保留/清理四判据 (死元组 / 水位·天花板 / 删除量趋势 / 超窗未清)
    try:
        from store_alerts import judge as _store_judge
        for _lvl, _msg in _store_judge(_sv):
            _sa(_lvl, _msg)
    except Exception as _sae:  # noqa: BLE001 — 判定模块缺失必须**显式可见**, 不许静默降级
        _sa("🟡", f"store_alerts 判定模块不可用 (保留/清理判据未生效): {str(_sae)[:60]}")
    _at, _as_n = _sv.get("anchor_total") or 0, _sv.get("anchor_stale") or 0
    _crh = _sv.get("comment_refresh_age_h", 999)
    if _at and _as_n and (_as_n / _at) > 0.3 and (_crh if _crh >= 0 else 999) > 24:
        _sa("🟡", f"锚点陈旧 {_as_n}/{_at} 且 24h 无刷新打点 — 评论刷新未在跑")
    OUT["store"] = _sv
except Exception as e:  # noqa: BLE001
    OUT["store"] = {"status": "⚠️", "err": str(e)[:80]}

# 12. 运维脚本归属卫生 (2026-09-12 owner 定调)
#   原则: **运维脚本只待在运维机** (/opt/vibedollar-ops/)。业务机只允许被
#   cron 调用 / 被巡检 SSH 采集的那几个 —— 多出来的就是漂移 (历史上出过:
#   inspect.py 三份副本, 其中 scripts/inspect.py 还遮蔽了标准库 inspect,
#   让 `python scripts/xxx.py` 直接崩)。
_OPS_ALLOW = {"/opt/vibedollar/ops": {"ops_check.py", "mkt_check.py", "pg_backup.sh",
                                           # 2026-09-17: ops_check 的判定模块 (纯函数, 同目录)
                                           "store_alerts.py",
                                           # 2026-09-23 (owner "做成巡检"): 采集/养号巡检项 ——
                                           # 被运维机 inspect.py 用 SSH 调用, 属"业务机该有的"。
                                           "monitor_check.py"},
              # export_runlog.py 看着像"运维脚本"，其实是**业务机该有的**：
              # 运维机 backup.sh 用 `ssh $BIZ "/opt/vibedollar/venv/bin/python
              # /opt/vibedollar/scripts/ops/export_runlog.py …"` 在**业务机本地**执行
              # (run_log 25h 导出 → 运维机 logs 快照)。2026-09-14 之前它不在白名单里，
              # 一度被当成多余脚本 —— 差点清掉，清掉会断运维机的日志备份链。
              "/opt/vibedollar/scripts/ops": {"fetch_inbound.py", "export_runlog.py"}}
try:
    _mis = []
    for _d, _allow in _OPS_ALLOW.items():
        if os.path.isdir(_d):
            for _f in sorted(os.listdir(_d)):
                if _f.endswith(".pyc") or _f == "__pycache__":
                    continue
                if ".bak_" in _f or _f.startswith("."):
                    continue          # 部署备份/隐藏文件不算漂移
                if _f not in _allow:
                    _mis.append(f"{_d}/{_f}")
    # 12b (2026-09-15): **根目录**被 systemd 执行的脚本 —— 09-13 事故的盲区。
    #   当年 _pool_phase_supervisor.sh 被 systemd 直接执行却从未入库, 而 §12 只看
    #   ops/ 与 scripts/ops/ 两个目录 → 根目录完全没覆盖 → 无人发现(靠备份才发现)。
    #   做两件事: ① **不变量**: systemd ExecStart 里出现的根目录 .sh/.py 必须在
    #   清单内(否则 §13 比不到它的内容); ② **点名**: 根目录白名单外多出来的脚本。
    _ROOT = "/opt/vibedollar"
    _ROOT_ALLOW = {
        # 被 systemd 直接执行 (在清单内, §13 比对内容)
        "_pool_phase_supervisor.sh",
        # 接力启动入口 (手动调用)
        "_start_pool_phase.sh",
        # internal_api.service 的 uvicorn app —— 按**模块名** internal_api:app 加载, 不是路径
        "internal_api.py",
        # 业务机邮件库 (internal_api / mcp 侧引用)
        "mailer.py",
        "launch_em.sh", "launch_ss.sh",
        # 2026-09-15 逐项查证过引用, **不是遗留垃圾**:
        #   调用方 = _tools/pool_phase_supervisor.sh 的 c2_alive()(第 70-74 行), 按**精确命令行**
        #   "bash /opt/vibedollar/_c2_supervisor2.sh"|".../_c2_supervisor.sh" 识别它们。
        #   为何必须留: 该 nohup 看守会在 429 冷却后自己起下一轮; 若接力认不出它, 会在冷却
        #   间隙误判"没人跑"而**并跑第二个回填 → 双倍请求**(上游本来就在限流)。
        #   (同批的 _c2_run.sh 查证为**零引用**, 已于 2026-09-15 归档到
        #    backup/legacy_c2_20260915/, 故不在白名单内 —— 若它再出现, §12 会 ⚠️ 提醒。)
        "_c2_supervisor.sh", "_c2_supervisor2.sh",
    }
    _bad_root, _extra_root = [], []
    _live = set()
    try:
        with open("/opt/vibedollar/scripts/systemd-scripts.json", encoding="utf-8") as _mf:
            _live = {e.get("live") for e in (json.load(_mf).get("entries") or [])}
    except Exception:  # noqa: BLE001
        _live = set()
    # ① 不变量: systemd 引用的根目录脚本必须在清单里
    #    ([.] 而非 \. 以避免转义; 只取根目录那一层)
    _exec_paths = sh("grep -hoE '/opt/vibedollar/[A-Za-z0-9_.-]+[.](sh|py)' "
                     "/etc/systemd/system/*.service 2>/dev/null | sort -u")
    for _p in (_exec_paths or "").splitlines():
        _p = _p.strip()
        if not _p or os.path.dirname(_p) != _ROOT:
            continue
        if _p not in _live:
            _bad_root.append(f"{_p} (被 systemd 执行但不在清单 → §13 比不到内容)")
    # ② 点名: 根目录多出来的 .sh/.py
    if os.path.isdir(_ROOT):
        for _f in sorted(os.listdir(_ROOT)):
            if not (_f.endswith(".sh") or _f.endswith(".py")):
                continue
            if _f in _ROOT_ALLOW:
                continue
            _extra_root.append(f"{_ROOT}/{_f}")
    OUT["ops_root"] = {
        "status": "⚠️" if (_bad_root or _extra_root) else "✅",
        "not_in_manifest": _bad_root[:10],
        "extras": _extra_root[:10],
        "allow": sorted(_ROOT_ALLOW),
        "note": "根目录脚本: systemd 引用的必须在清单内(不变量); 白名单外的一律点名(extras)",
    }
    if os.path.exists("/opt/vibedollar/scripts/inspect.py"):
        _mis.append("/opt/vibedollar/scripts/inspect.py (遮蔽 stdlib inspect!)")
    OUT["ops_hygiene"] = {
        "status": "✅" if not _mis else "⚠️",
        "misplaced": _mis[:10],
        # 总数 (2026-09-14): 报告侧只渲染前 3 条 → 没有总数时"15 项"会显示成"3 项",
        # 规模被藏住 (实测: CI 整目录下发 scripts/ops 造成 15 项, 报告只报 3)。
        "misplaced_n": len(_mis),
        "note": "运维脚本归运维机 /opt/vibedollar-ops/; 业务机只留被 cron/巡检调用的",
    }
except Exception as e:
    OUT["ops_hygiene"] = {"status": "⚠️", "err": str(e)[:60]}

# 13. systemd/cron 脚本漂移 (2026-09-13 owner 定调 ③)
#   事故: `_pool_phase_supervisor.sh` 被 systemd 直接执行却**从未入库** →
#   我拿仓库旧版 (3 阶段) 覆盖线上真身 (5 阶段, 含 C6/C2'), 删掉两个阶段,
#   靠备份才发现。§12 的"归属卫生"只看目录里有没有多余文件, **不看内容**,
#   也**不覆盖根目录被 systemd 执行的脚本** → 这类漂移无人发现。
#   本段消费 `scripts/systemd-scripts.json` (由 scripts/check_systemd_scripts.py
#   --update 生成并提交), 在业务机比对每个脚本的**内容 md5** + (清单标了 need_exec 的)
#   **可执行位** —— 2026-09-19 pg_backup.sh 事故: 内容 md5 逐字节相同, 但部署时丢了 +x
#   → cron 直执行 rc=126, 第 1 行都没跑到, backup.log 静默两天。
try:
    import hashlib as _hl
    _mani_path = "/opt/vibedollar/scripts/systemd-scripts.json"
    _sh13 = {"status": "✅", "drift": [], "missing": [], "noexec": [], "checked": 0}
    if not os.path.exists(_mani_path):
        _sh13["status"] = "🟡"
        _sh13["note"] = "清单缺失 (部署 scripts/systemd-scripts.json 后生效)"
    else:
        with open(_mani_path, encoding="utf-8") as _f:
            _mani = json.load(_f)
        for _e in (_mani.get("entries") or []):
            _live = _e.get("live") or ""
            if not os.path.exists(_live):
                _sh13["missing"].append(_live)
                continue
            try:
                with open(_live, "rb") as _lf:
                    _md5 = _hl.md5(_lf.read().replace(b"\r\n", b"\n")).hexdigest()
            except Exception:  # noqa: BLE001
                _sh13["missing"].append(_live)
                continue
            _sh13["checked"] += 1
            if _md5 != (_e.get("md5") or ""):
                _sh13["drift"].append(_live)
            # 2026-09-19 (备份静默事故): **权限也是期望值的一部分** —— md5 逐字节相同
            # 但丢了 +x 的 cron 直执行脚本照样 rc=126 "Permission denied", 而且
            # 死在第 1 行之前, 连一条 log 都写不出来 (pg_backup.sh 静默了整整两天)。
            # md5 比对看不见权限, 所以这一条必须单独判。
            if _e.get("need_exec") and not os.access(_live, os.X_OK):
                _sh13["noexec"].append("%s (mode %s)"
                                       % (_live, oct(os.stat(_live).st_mode & 0o777)))
        if _sh13["drift"]:
            _sh13["status"] = "🔴"
            _sh13["alert"] = (f"{len(_sh13['drift'])} 个被 systemd/cron 执行的脚本"
                              f"与仓库不一致 (漂移) — 见 drift 列表")
        elif _sh13["noexec"]:
            _sh13["status"] = "🔴"
            _sh13["alert"] = ("%d 个被**直接执行**的脚本丢了可执行位 (内容与仓库一致, "
                              "但 cron/systemd 直执行会 rc=126) — chmod +x: %s"
                              % (len(_sh13["noexec"]), ", ".join(_sh13["noexec"])))
        elif _sh13["missing"]:
            _sh13["status"] = "🟡"
            _sh13["alert"] = f"{len(_sh13['missing'])} 个清单脚本在业务机缺失"
    OUT["script_drift"] = _sh13
except Exception as e:  # noqa: BLE001
    OUT["script_drift"] = {"status": "⚠️", "err": str(e)[:80]}

# 14. 目录「全量腿」(C6 分带枚举) 停滞告警
#   2026-09-15（计划文档 §5.2 修复设计第 4 条「可观测」）。
#   教训：C6 游标自 09-13 起**冻结整整 2 天**，期间巡检**毫无反应** —— 腿停了没人知道，
#   这才是那次事故代价最大的部分（不是"扫得慢"）。
#   ⚠️ 2026-09-19 (owner 批"修" **两层假阳性**): 本段此前自己就是假阳性源 ——
#     ① 判据只看 last_progress_at + 两个魔法数 (3h / 24h): 而本接力**每循环只跑一次阶段2**,
#        循环 8~18h → "C6 在跑但所有分带已 8.8h 未推进 — 卡死" **每循环必亮一次**;
#     ② 文案把"一遍已试完全部带"断言成"多为上游 422 锁死" —— 实测那种带只占少数:
#        02:28–02:35 那遍 6 个"零推进"里 **4 个其实页在推进** (upsert 幂等 → 没有新行);
#     ③ 旧写法的 pgrep 模式 **自匹配执行它的那个 sh -c** → "C6 在跑" 恒真 (见下面 _c6["running"])。
#   现口径 (**与看守同一条谓词** C6_STALE_PRED, 静态守卫比对字面量):
#     · 逐带停滞 = 连续 N 遍零页推进 (DB 列 no_progress_passes, 看守每遍写) **且**
#       last_progress_at **与** last_pass_done_at **都**过窗 W;
#     · W 由看守按**循环时长**推得并落进节奏戳 → 报告里显示 (不再是拍脑袋的 3h/24h);
#       缺戳 → 兜底 24h 且**明说**是兜底;
#     · "整条腿停摆" (连续遍计数只在被喂到时才涨) 由 c6_leg_age_level 单独管;
#     · "上游拒绝 (upstream_refused)" 只说 locked 戳里点名的带; "有页无新行" 是**健康**的。
try:
    _c6 = {"status": "✅", "running": False, "rows": None,
           "legacy_cursor": 0, "legacy_cursor_date": "", "legacy_age_h": None}
    _cur = "/opt/vibedollar/_sub_catalog_c6.cursor"
    # ⚠️ 自匹配: 本句由 sh -c "pgrep …" 执行, 那个 shell 的 cmdline 里就含模式串 →
    #   旧写法 (pgrep -f 直接给模式串) **恒为真**(实测), 于是"C6 在跑"是假象。
    #   [.] 让模式与自身的字面量不再相等, 再滤掉 sh -c / pgrep 作双保险。
    _c6["running"] = bool(sh("pgrep -af 'scripts[.]sub_catalog --scan' 2>/dev/null "
                             "| grep -v 'sh -c' | grep -v 'pgrep' | head -1"))
    if os.path.exists(_cur):
        # 仅作**信息展示**：这是分带轮转上线前的历史游标，**已不再被写入**。
        try:
            with open(_cur, encoding="utf-8") as _f:
                _c6["legacy_cursor"] = int((_f.read() or "0").strip() or 0)
        except Exception:  # noqa: BLE001
            _c6["legacy_cursor"] = 0
        if _c6["legacy_cursor"]:
            _c6["legacy_cursor_date"] = time.strftime(
                "%Y-%m-%d", time.localtime(_c6["legacy_cursor"]))
        _c6["legacy_age_h"] = round(
            max(0, int(time.time() - os.path.getmtime(_cur))) / 3600.0, 1)
    try:
        _cc = db_conn()
        _c6["rows"] = _cc.execute("SELECT COUNT(1) FROM sub_catalog").fetchone()[0]
        # ── 14b-0 阈值来源: 看守落的**节奏戳** (唯一真源; 由循环时长推得) ──
        #   为什么不再写 3h / 24h: 本接力每循环只跑一次阶段2, 循环 8~18h →
        #   任何固定小时窗都会**每循环假亮一次** ("所有分带已 8.8h 未推进" 就是这么来的)。
        _rh_age, _rh = None, None
        try:
            _rh_age = round(max(0, int(time.time() - os.path.getmtime(_C6_RHYTHM))) / 3600.0, 1)
            with open(_C6_RHYTHM, encoding="utf-8") as _rf:
                _rh = c6_rhythm_stale_h(_rf.read())
        except Exception:  # noqa: BLE001 — 缺戳 = 看守还没升级/没跑过 → 走兜底并**明说**
            _rh = None
        if _rh:
            _c6["cycle_h"], _np, _w = _rh[0], int(_rh[1]), _rh[2]
            _c6["stale_src"] = "rhythm"
        else:
            _c6["cycle_h"], _np, _w = None, C6_STALE_PASSES, C6_STALE_WINDOW_DEFAULT_H
            _c6["stale_src"] = "default"
        _c6["stale_passes"], _c6["stale_h"] = _np, _w
        _c6["rhythm_age_h"] = _rh_age
        # 连续遍账本列在不在 (看守升级前没有) → 不在就**显式降级**成"只按时间窗",
        # 并把降级写进报告 —— 静默降级是本仓库最忌讳的那类"看不见的失效"。
        _has_npp = False
        try:
            _has_npp = bool(list(_cc.execute(
                "SELECT 1 FROM information_schema.columns WHERE "
                "table_name='sub_catalog_band_state' AND column_name='no_progress_passes'")))
        except Exception:  # noqa: BLE001
            _has_npp = False
        _c6["streak_col"] = _has_npp
        _pred = (c6_stale_sql(_w, _np) if _has_npp
                 else C6_STALE_PRED_TIME % (float(_w), float(_w)))
        _c6["stale_pred"] = _pred
        # 14b: **逐带**停滞 —— 与看守**同一条谓词** (C6_STALE_PRED), 不是"另一个口径"。
        #   两个时间戳**都**过窗才算停滞: 只看 last_progress_at 会把"已枚举到末端、
        #   last_pass_done_at 还在窗内"的带误报成停滞 (owner 2026-09-19 指出的第二层)。
        _alerts, _stale, _btot, _never, _gage = [], [], 0, [], None
        _stale_names = []   # 2026-09-20: 停滞带名 (判级要用 locked 戳归因)
        _sel = ("SELECT band, "
                + ("COALESCE(no_progress_passes,0), " if _has_npp else "-1, ")
                + "EXTRACT(EPOCH FROM (now() - last_progress_at))/3600.0, "
                + "EXTRACT(EPOCH FROM (now() - last_pass_done_at))/3600.0, "
                + "COALESCE(passes,0), CASE WHEN " + _pred + " THEN 1 ELSE 0 END "
                + "FROM sub_catalog_band_state ORDER BY min_subs")
        for _r in _cc.execute(_sel):
            _btot += 1
            _npp, _ap, _ad = int(_r[1]), _r[2], _r[3]
            if _ap is not None and (_gage is None or float(_ap) > _gage):
                _gage = float(_ap)
            if _r[5]:
                _stale.append("%s(连续 %s 遍零页; 未推进 %s; 走完过 %s)" % (
                    _r[0], _npp if _npp >= 0 else "?",
                    "从未" if _ap is None else (str(round(float(_ap), 1)) + "h"),
                    "从未" if _ad is None else (str(round(float(_ad), 1)) + "h")))
                _stale_names.append(_r[0])
            # 信息项(**不作告警**): 该带是否走完过一整轮。上游受限时"走完"可能长期
            #   达不到 —— 所以只作为**可读信号**给出, 不据此判故障。
            if not _r[4]:
                _never.append(_r[0])
        _cc.close()
        _c6["bands_total"] = _btot
        _c6["bands_stale_names"] = _stale_names
        _c6["bands_never_completed"] = _never
        _c6["bands_stale"] = _stale            # 口径已变 (旧字段名 bands_stale_24h)
        _c6["bands_stale_n"] = len(_stale)
        _c6["bands_progress_age_h"] = None if _gage is None else round(_gage, 1)
        # 2026-09-20: locked 戳(哪些带被上游拒)**必须先读** —— 判级要用它归因。
        _refused, _other = [], []
        try:
            with open(_C6_LOCKED, encoding="utf-8") as _lk:
                for _ln in _lk:
                    _lkm = re.search(r"band=(\S+).*reason=(\S+)", _ln)
                    if _lkm:
                        (_refused if _lkm.group(2) == "upstream_refused"
                         else _other).append(_lkm.group(1))
        except Exception:  # noqa: BLE001
            pass
        _stale_refused = len([b for b in _stale_names if b in set(_refused)])
        _lvl, _msg, _info = c6_stale_level(len(_stale), _btot, _c6["running"], _np, _w,
                                           _c6["stale_src"], refused_n=_stale_refused)
        _c6["stale_info"] = _info
        if _lvl:
            _alerts.append(_msg)
        # 整条腿停摆 (连续遍计数只在"被喂到时"才涨) —— 阈值同样由节奏推得, 单独一条判据。
        # 整条腿停摆: 入参是**节奏戳龄**(上次阶段2 开跑距今), 不是分带里最旧的推进时间。
        _lvl2, _msg2 = c6_leg_age_level(_c6["cycle_h"], _rh_age, _c6["running"])
        if _lvl2:
            _alerts.append(_msg2)
        if not _has_npp:
            _alerts.append("C6 判据**降级**: DB 缺 no_progress_passes 列 (看守未升级) "
                           "→ 连续遍判据失效, 只剩时间窗")
        # 14c (2026-09-15; **2026-09-18 P3-a 归因**): 阶段2 上次是否**非正常收尾**。
        #   必须让它可见 —— 否则 C6_MAX_SECONDS 只是把"静默饿死"换成"静默截断"
        #   (同一类看不见的降级, 见坑列表 §C.2)。正常完成时 supervisor 会删掉该 stamp。
        #   ⚠️ 2026-09-19 (owner 批"修"): 只有 locked 戳里 reason=upstream_refused 的带
        #     才配说"上游拒绝"; "有页无新行"(no_new_rows) 是**健康**的, 只作信息 ——
        #     旧文案一律断言"多为上游 422 锁死", 而实测那种带其实在推进。
        # 观察戳里两类分开数: "有页无新行"(健康) 与 "零页但非上游拒绝"(实测 10k-50k 那种
        #   "从头开始 + before=1970 被上游 400" → 零页 rc=0)。**都不告警**, 只在报告里点名。
        _nr, _zr = 0, 0
        try:
            with open(_C6_NOROWS, encoding="utf-8") as _nf:
                for _ln in _nf:
                    if "reason=no_new_rows" in _ln:
                        _nr += 1
                    elif "reason=zero_pages_rc" in _ln:
                        _zr += 1
        except Exception:  # noqa: BLE001
            pass
        _c6["locked_refused"] = _refused
        _c6["locked_other"] = _other
        _c6["no_new_rows"] = _nr
        _c6["zero_pages_other"] = _zr
        # ⚠️ 归因**无条件**采集: 只在"戳存在"的分支里取, 会让"正常完成"显示成"未归因"
        #   (2026-09-19 实测踩到 —— 报告里那句 上次收尾: 未归因 就是这么来的)。
        _c6["budget_hit_reason"] = str(_pool.get("c6_end_reason") or "")
        _bs = "/opt/vibedollar/_sub_catalog_c6.budget_hit"
        if os.path.exists(_bs):
            _bage = round(max(0, int(time.time() - os.path.getmtime(_bs))) / 3600.0, 1)
            _c6["budget_hit_age_h"] = _bage
            try:
                with open(_bs, encoding="utf-8") as _bf:
                    _c6["budget_hit_detail"] = _bf.read().strip()[:160]
            except Exception:  # noqa: BLE001
                pass
            # 戳里带的 stale_bands (格式: "TS elapsed=..s max=..s stale_bands=N catalog=M")
            _bstale = None
            _bm = re.search(r"stale_bands=(\d+)", _c6.get("budget_hit_detail") or "")
            if _bm:
                _bstale = int(_bm.group(1))
            _c6["budget_hit_stale_bands"] = _bstale
            _lvb, _msgb = c6_stamp_level(_bstale, _c6["budget_hit_reason"], _bage,
                                         len(_refused), _nr, _np)
            _c6["budget_hit_level"] = _lvb
            if _lvb:
                # 2026-09-20 (owner 反馈: 两段拼在一行读起来像"现在还在停滞"): 戳是**当时**
                #   的状态快照, 与"当前停滞数"可能已经不同 —— 当前为 0 时必须点名, 否则
                #   人会把 15h 前的历史当成实时故障 (owner 连收 3 次同一条就是这个观感)。
                if not _c6.get("bands_stale_n"):
                    _msgb += "（当前停滞 0 个 —— 该戳是当时的状态快照）"
                _alerts.append(_msgb)
        else:
            # 戳不存在 = 阶段2 上一次是**正常完成** (supervisor 在完成分支里 rm -f)
            _c6["budget_hit_age_h"] = None
            _c6["budget_hit_stale_bands"] = 0
        if _alerts:
            _c6["status"] = "🟡"
            _c6["alert"] = "；".join(_alerts)
    except Exception as e:  # noqa: BLE001
        _c6["bands_err"] = str(e)[:80]
    OUT["catalog_c6"] = _c6
except Exception as e:  # noqa: BLE001
    OUT["catalog_c6"] = {"status": "⚠️", "err": str(e)[:80]}

# 14e. 供需四段 (判定口径) 覆盖 (2026-09-2x owner 审计 "Supply/Demand 为什么空了")
#   为什么必须进巡检: active 但 sd_json 空的订阅, 评分时**没有产品定位** (判定口径缺失),
#   而这件事以前**完全不可见** —— 只能靠人打开 app 看见四个空框。
#   成因 (已查实): 2026-09-03 那次回填把脏值清空却不留痕 + 2026-09-05 起后端去 LLM 停掉
#   sd_json 生成 -> 清掉的再没人补, 新建的也从不生成。
#   修复两条路: 定向重建 python3 -m backfill_sd_json --mode active --ids ... ,
#   或让 agent 调 vibe_sd_update (后台**不会**自动生成)。
_sd = {"status": "✅", "active": 0, "active_missing": 0, "top": [], "note": ""}
try:
    _sc = db_conn()
    _sr = _sc.execute("SELECT count(1), sum(CASE WHEN length(coalesce(sd_json,''))=0 "
                      "THEN 1 ELSE 0 END) FROM product_subs WHERE status='active'").fetchone()
    _sd["active"] = int(_sr[0] or 0)
    _sd["active_missing"] = int(_sr[1] or 0)
    if _sd["active_missing"]:
        _sd["top"] = ["%s x%s" % (str(x[0]), x[1]) for x in _sc.execute(
            "SELECT left(api_key, 18) k, count(1) FROM product_subs "
            "WHERE status='active' AND length(coalesce(sd_json,''))=0 "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 3").fetchall()]
        _sd["status"] = "🟡"
        _sd["alert"] = ("%d/%d 个 active 订阅**缺供需四段**(判定口径) — 评分时没有产品"
                         "定位; 修复: python3 -m backfill_sd_json --mode active --ids ... "
                         "或让 agent 调 vibe_sd_update (后台不会自动生成)"
                         % (_sd["active_missing"], _sd["active"]))
        _sd["note"] = "分布: " + ", ".join(_sd["top"])
    # 语言漂移 (owner 2026-09-2x: "agent 端应该配置默认语言, 以防语言漂移"):
    #   逐条比"四段实际语言 vs 目标语言 (订阅级 -> 账号级 -> 自动判)"。
    #   实测踩到: 同账号里 sub 400 中文 / sub 375 英文 —— 评分上下文语言不一致本身即漂移。
    #   189 行秒级; 判据与写入侧 (vibe_sd_update 的 lang_mismatch) **同一函数**, 不会两套口径。
    try:
        from vibedollar_v2.pipeline import product_match as _pm_l
        _drift = []
        for _r in _sc.execute("SELECT id, left(api_key,18), coalesce(sd_json,'') "
                              "FROM product_subs WHERE length(coalesce(sd_json,''))>0").fetchall():
            try:
                _dd = json.loads(_r[2])
            except Exception:  # noqa: BLE001
                _dd = {}
            _got = _pm_l.detect_lang(_dd.get("supply_side"), _dd.get("demand_side"),
                                     _dd.get("core_friction"), _dd.get("demand_pain"))
            _eff = _pm_l.resolve_lang(_sc, _r[0])
            if _got != _eff["lang"]:
                _drift.append("sub %s(%s) 实际 %s / 目标 %s(%s)"
                              % (_r[0], _r[1], _got, _eff["lang"], _eff["lang_source"]))
        _sd["lang_drift"] = len(_drift)
        _sd["lang_drift_sample"] = _drift[:3]
        if _drift:
            _sd["status"] = "🟡"
            _sd["alert"] = ((_sd.get("alert") + " ; ") if _sd.get("alert") else "") + (
                "%d 个订阅的供需四段语言 != 目标语言 (防漂移): %s —— 用目标语言重写"
                " (vibe_sd_update / backfill_sd_json --mode active --ids ...)"
                % (len(_drift), "; ".join(_drift[:2])))
    except Exception as _de:  # noqa: BLE001
        _sd["lang_err"] = str(_de)[:60]
    _sc.close()
except Exception as _sde:  # noqa: BLE001
    _sd["err"] = str(_sde)[:80]
OUT["sd_scope"] = _sd

# 15. 反向漂移 —— 线上有 / 仓库无 (2026-09-19 owner 定调; 与 §13 **互补**)
#   根因: deploy_python.py --check-only **只做正向比对** (仓库→线上), "线上多出来的
#   文件"完全看不见 —— 实测业务机上躺着三个从未入库的 provider 文件
#   (anysearch / kevsosmooth / prowlo; 2026-09-19 已收进仓库)。这类漂移能长期潜伏,
#   而回滚时按仓库旧版覆盖就会把线上真身弄丢 (2026-09-13 事故)。
#   期望集 = /opt/vibedollar/scripts/systemd-scripts.json 的 expect 段 (由
#   scripts/check_systemd_scripts.py --update 从**仓库**生成, 随部署一起下发)。
#   ⚠️ 分工: §13 比**内容** (md5, 正向) / §15 比**存在性** (反向) —— 两条都要在,
#      只有正向时的盲区就是这一节存在的原因。
#   判级/白名单是纯函数 (reverse_drift_judge / reverse_drift_allowed),
#   tests/test_reverse_drift.py 守着 (含"合成野文件应报警、白名单项不报警"逆测)。
try:
    _rd = {"status": "✅", "extra": [], "extra_n": 0, "allowed_n": 0,
           "scanned": 0, "dirs": [], "expect_n": 0}
    _rd_mp = "/opt/vibedollar/scripts/systemd-scripts.json"
    _rd_exp = {}
    try:
        with open(_rd_mp, encoding="utf-8") as _rf:
            _rd_exp = (json.load(_rf).get("expect") or {})
    except Exception as _rfe:  # noqa: BLE001
        _rd["err"] = "清单读不到: %s" % str(_rfe)[:60]
    _rd_files = _rd_exp.get("files") or []
    _rd_dirs = list(_rd_exp.get("dirs") or ["vibedollar_v2", "scripts", "ops"])
    _rd["expect_n"] = len(_rd_files)
    _rd["dirs"] = _rd_dirs
    if not _rd_files:
        # 清单是旧的 (还没有 expect 段) —— 必须**显式可见**: 静默跳过等于这条检查
        # 从没生效过, 而报告还是绿的 (本仓库最忌讳的"看不见的降级")。
        _rd["status"] = "🟡"
        _rd["alert"] = ("反向漂移**未生效**: 业务机清单缺 expect 段 —— 部署新的 "
                        "scripts/systemd-scripts.json 后才有期望集")
    else:
        _rroot = "/opt/vibedollar"
        _rlive = []
        for _rdd in _rd_dirs:
            _rbase = os.path.join(_rroot, _rdd)
            if not os.path.isdir(_rbase):
                continue
            for _rdp, _rdn, _rdf in os.walk(_rbase):
                _rdn[:] = [x for x in _rdn if x != "__pycache__"]
                for _fn in _rdf:
                    _rlive.append(os.path.relpath(os.path.join(_rdp, _fn),
                                                  _rroot).replace(os.sep, "/"))
        try:
            # 根目录一层: 接力脚本/启动脚本/密钥都在这层 (深扫会把 venv/ 的几万个
            # 文件全拖进来 —— 那是扫描范围问题, 不是漂移问题)
            for _fn in sorted(os.listdir(_rroot)):
                if os.path.isfile(os.path.join(_rroot, _fn)):
                    _rlive.append(_fn)
        except Exception:  # noqa: BLE001
            pass
        _rd.update(reverse_drift_judge(_rlive, _rd_files))
        if _rd["extra_n"]:
            _rd["status"] = "🟡"
            _rd["alert"] = ("%d 个文件**线上有、仓库没有**且不在白名单 — 线上可能跑着"
                            "没进版本库的代码; 前 %d 条: %s"
                            % (_rd["extra_n"], len(_rd["extra"]),
                               ", ".join(_rd["extra"])))
    OUT["reverse_drift"] = _rd
except Exception as e:  # noqa: BLE001
    OUT["reverse_drift"] = {"status": "⚠️", "err": str(e)[:80]}

# 14d. **rules 补齐腿** (阶段6, 2026-09-18 owner: "全目录的 sub rules 必须自动补齐,
#      随 sub_catalog 更新自动跟进, 不许再手动跑") —— 此前这条腿**完全不可见**:
#   接力看守里根本没有 rules 腿 (实测 grep 无命中), cron 只有每月 1 日的目录枚举,
#   而那个枚举端点 (/api/subreddits/search) **不带 rules** → 新 sub 的 rules_json 恒 NULL。
#   本段给出四件事 (owner 要"看得见"):
#     ① 待补条数 (判据 = scripts/fetch_sub_rules.py 的 PENDING_SQL: rules_json IS NULL)
#     ② 结构化待补 (rules_json 有、structured 没有 = 配对腿没跟上)
#     ③ **结构化落后取货多久** (max(rules_analyzed_at) vs max(rules_fetched_at)) → > 48h 🟡
#     ④ 上次是否**因预算提前结束** (stamp) —— 截断必须可见 (2026-09-15 口径)
#   ⚠️ 待补判据**不是** rules_fetched_at IS NULL: 那是**枚举器**写的"文本刷新时间",
#      线上全表 158,008 行 100% 有值 (2026-09-18 实测) → 用它判 pending 一个都选不出来。
#   ⚠️ 用 jsonb_exists(..) 而不是 `jsonb ? 'structured'`: 本连接 (PgConn) 的 SQLite→PG 桥
#      会把字符串外的 `?` 换成 %s (db.py:178) → 语法错。
try:
    _rl = {"status": "✅"}
    _rlc = db_conn()
    try:
        _rr = _rlc.execute(
            "SELECT count(1) FILTER (WHERE rules_json IS NULL), "
            "       count(1) FILTER (WHERE rules_json IS NOT NULL "
            "            AND NOT jsonb_exists(rules_json, 'structured')), "
            "       count(1) FILTER (WHERE rules_json->>'missing' = 'true'), "
            "       count(1) FILTER (WHERE rules_json IS NOT NULL), "
            "       count(1), "
            "       EXTRACT(EPOCH FROM (max(rules_fetched_at) - max(rules_analyzed_at))) / 3600.0, "
            "       EXTRACT(EPOCH FROM (now() - max(rules_analyzed_at))) / 3600.0 "
            "FROM sub_catalog").fetchone()
        _rl["pending"] = int(_rr[0] or 0)
        _rl["struct_pending"] = int(_rr[1] or 0)
        _rl["negative_cached"] = int(_rr[2] or 0)
        _rl["with_rules"] = int(_rr[3] or 0)
        _rl["total"] = int(_rr[4] or 0)
        # 2026-09-18 实测: max(rules_analyzed_at) 会**略微晚于** max(rules_fetched_at)
        #   (合并腿在抓取之后才写 rules_analyzed_at=now()) → 差值为负, 报告里显示
        #   "-0.0h" 很怪。夹到 0 (只表示"结构化没落后", 不是缺失)。
        _rl["lag_h"] = None if _rr[5] is None else max(0.0, round(float(_rr[5]), 1))
        _rl["analyzed_age_h"] = None if _rr[6] is None else round(float(_rr[6]), 1)
        _rl["coverage_pct"] = (round(_rl["with_rules"] * 100.0 / _rl["total"], 1)
                               if _rl["total"] else 0.0)
        _rs = "/opt/vibedollar/_sub_catalog_rules.budget_hit"
        if os.path.exists(_rs):
            _rl["stamp_age_h"] = round(max(0, int(time.time() - os.path.getmtime(_rs))) / 3600.0, 1)
            try:
                with open(_rs, encoding="utf-8") as _rf:
                    _rl["stamp_detail"] = _rf.read().strip()[:160]
            except Exception:  # noqa: BLE001
                pass
            _rm = re.search(r"pending=(\d+)", _rl.get("stamp_detail") or "")
            _rl["stamp_pending"] = int(_rm.group(1)) if _rm else None
            _rm2 = re.search(r"rounds=(\d+)/(\d+)", _rl.get("stamp_detail") or "")
            if _rm2:
                _rl["stamp_rounds"] = "%s/%s" % (_rm2.group(1), _rm2.group(2))
        else:
            _rl["stamp_age_h"] = None
            _rl["stamp_pending"] = None
        # 2026-09-18 任务A: **scope 复核闸门** (fail-closed) 的可见性 —— 四个数:
        #   scope_placed (structured.scope.text 非空) / scope_reviewed (复核表行数)
        #   / scope_drop (判 drop) / scope_dirty (落了但复核表里没有 keep 判定 = 脏值残留)。
        #   为什么必须进巡检: 闸门是"没 keep 就不落", 而"复核腿没跑 / 表被清 / merge 走了老
        #   代码"这三种情况都**不报错** —— 只会静默留下读不出来的话题范围 (实测 11% 那一批),
        #   只有计数能看见。scope_placed 只碰 sub_catalog, 放最前 (不让下面的表缺失连累它)。
        _rl["scope_placed"] = int(_rlc.execute(
            "SELECT count(1) FROM sub_catalog "
            "WHERE rules_json->'structured'->'scope'->>'text' IS NOT NULL "
            "AND rules_json->'structured'->'scope'->>'text' <> ''").fetchone()[0] or 0)
        try:
            _srr = _rlc.execute(
                "SELECT count(1), count(1) FILTER (WHERE verdict='keep'), "
                "count(1) FILTER (WHERE verdict='drop') FROM sub_scope_llm").fetchone()
            _rl["scope_reviewed"] = int(_srr[0] or 0)
            _rl["scope_keep"] = int(_srr[1] or 0)
            _rl["scope_drop"] = int(_srr[2] or 0)
            _rl["scope_dirty"] = int(_rlc.execute(SCOPE_DIRTY_SQL).fetchone()[0] or 0)
        except Exception as _se:  # noqa: BLE001
            # 表还没建 (没跑过 --scope-review) → 三个数都是 None (**不是 0**):
            #   0 会被读成"复核过但都是 drop", None 才如实表示"读不到"。
            _rl["scope_reviewed"] = _rl["scope_keep"] = _rl["scope_drop"] = None
            _rl["scope_dirty"] = None
            _rl["scope_err"] = str(_se)[:60]
            try:
                _rlc.rollback()      # 查询失败会中断当前事务, 不 rollback 后面的查全废
            except Exception:  # noqa: BLE001
                pass
        _lvr, _msgr = rules_leg_level(_rl["pending"], _rl["struct_pending"],
                                      _rl["lag_h"], _rl.get("stamp_age_h"),
                                      _rl.get("stamp_pending"), _rl.get("scope_dirty"))
        _rl["alert"] = _msgr
        if _lvr:
            _rl["status"] = _lvr
    finally:
        _rlc.close()
    OUT["rules_leg"] = _rl
except Exception as e:  # noqa: BLE001
    OUT["rules_leg"] = {"status": "⚠️", "err": str(e)[:80]}

# ── 北极星采集健康度 (2026-09-15) ──────────────────────────────
# 背景: 结果标记 delivered_log.outcome 原先要靠客户端**额外**调一次
#   vibe_mark_leads, 而评分是强制的(不解锁下一批)、标记不是 → 实测真实客户
#   618 行交付里只被标记过 5 条。outcome 空 → 词级 valid/invalid/contacted
#   面板全零, 词降权(F1)闭环不触发。2026-09-15 起 outcome 可随
#   vibe_submit_score 一并提交 (摩擦 2 次调用 → 1 次), 本项负责让它**看得见**。
# 判据刻意宽松: 只在"30 天完全零标记"时才告警 —— 刚上线标记量本来就低,
#   一上来就 🔴 会退化成噪音; 其余情况如实报数, 供人看趋势。
try:
    _ns = {}
    _nc = db_conn()
    try:
        _nak = [r[1] for r in _nc.execute("PRAGMA table_info(api_keys)").fetchall()]
        _ncs = "account_kind='customer'" if "account_kind" in _nak else "is_marketing=0"
        _ncs = _ncs.replace("account_kind", "a.account_kind")
        _ns["customer_delivered"] = _nc.execute(
            "SELECT COUNT(*) FROM delivered_log dl JOIN api_keys a "
            "ON a.api_key=dl.api_key WHERE " + _ncs).fetchone()[0]
        _ns["unmarked"] = _nc.execute(
            "SELECT COUNT(*) FROM delivered_log dl JOIN api_keys a "
            "ON a.api_key=dl.api_key WHERE " + _ncs
            + " AND (dl.outcome IS NULL OR dl.outcome='')").fetchone()[0]
        _cut30 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
        _ns["marked_30d"] = _nc.execute(
            "SELECT COUNT(*) FROM delivered_log dl JOIN api_keys a "
            "ON a.api_key=dl.api_key WHERE " + _ncs
            + " AND COALESCE(dl.marked_at,'')<>'' AND dl.marked_at >= ?",
            (_cut30,)).fetchone()[0]
    finally:
        _nc.close()
    _tot = _ns["customer_delivered"] or 0
    _ns["marked_pct"] = (round(100.0 * (_tot - _ns["unmarked"]) / _tot, 1)
                         if _tot else None)
    if _tot > 0 and _ns["marked_30d"] == 0:
        _ns["status"] = "⚠️"
        _ns["alert"] = (f"结果标记 30 天零记录 (客户交付 {_tot} 行, 未标记 "
                        f"{_ns['unmarked']}) — 北极星指标没有在采集; 客户端应在 "
                        "vibe_submit_score 里带 outcome, 或调 vibe_mark_leads")
    else:
        _ns["status"] = "✅"
    OUT["north_star"] = _ns
except Exception as e:  # noqa: BLE001
    OUT["north_star"] = {"status": "⚠️", "err": str(e)[:80]}

print(json.dumps(OUT, ensure_ascii=False))
