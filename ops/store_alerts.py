#!/usr/bin/env python3
"""语料库**保留/清理**的判定口径 (纯函数, 零 IO) —— ops_check §14 与测试共用。

为什么要单独成模块:
  · 阈值必须有**判据**, 而 ops_check.py 是"顶层全跑 + 打印单行 JSON"的脚本 → 导入它
    会把整套巡检跑一遍 (还要 SSH/DB), 做不了单测;
  · 放这里, tests/test_store_alerts.py 就能喂**构造数据**做逆测 (含阈值边界)。

阈值依据 (2026-09-17 首轮清理实测 —— 2,147,106 帖 + 291,164 评 / 199.5s):
  · **死元组比例**: 删完 post_store dead/live = 2.21M/4.29M = **51%**; autovacuum
    (触发阈 = 0.2×live+50 ≈ 86 万) 过了约 6 分钟才追上。这种"大删后的真空期"必须有人
    看得见 —— 若被长事务挡住, 巡检原先只有"ANALYZE 龄 >26h"这种**隔天**才响的信号。
    🟡 >30% (刚过大删量级) / 🔴 >60% (vacuum 明显落后或被挡)。
  · **水位 ÷ 政策天花板**: 新保留模型下天花板 = Σ每 sub 档位帽 (300/800/1500) + deep×30000
    ≈ 2,550 万行/表。水位贴天花板 = 取货/保留口径又错位。🟡 >40% / 🔴 >70%
    (unified 文档 §5.2 早已把这条列为"现在没有", 本次补上)。
  · **清理删除量趋势**: 首轮 244 万是**一次性**的; 之后单日仍 >50 万, 或**连续 3 日** >10 万,
    说明"每天都在裁大量" = 取货帽与保留帽又错位; **连续 3 日零删除** = 规则不再生效。
  · **抽样超窗未清**: 直接正向验证"规则真的在删" —— 专治"SQL 改了没生效"的静默失效。
"""
from __future__ import annotations

# 备份分层 (2026-09-17 owner "落地"): 元数据每日 / 语料每周 (见 cap300 文档 §7)
#
# 2026-09-19 (口径对齐): 阈值**必须由周期推导**, 不写死 —— 写死会掩盖"周期改了阈值没跟",
#   而"阈值与周期不匹配"的后果恰恰是**长期 🟡**(或更糟: 真停了也不报)。
#   两个周期都显式列在这里, 谁改周期谁就得改这里 (tests/test_store_alerts.py B5-B7 守着)。
#   ⚠️ 对齐的是**阈值**, 不是**判据**: 真实失败仍然照报 (2026-09-18/19 那条
#   "元数据 dump 已 48h 未更新" 就是**真失败** —— 生产者丢了可执行位, 见下面 dump_alerts)。
META_PERIOD_H = 24              # 业务机 cron `0 3 * * *` → 每日一份元数据 dump
FULL_PERIOD_D = 7               # 语料全量: 周日一份 (pg_backup.sh DOW=7)
STALE_GRACE_H = 6               # 巡检错峰余量: 运维机 03:15 拉、巡检每小时跑
DUMP_DIR_WARN_GB, DUMP_DIR_CRIT_GB = 15.0, 25.0   # dump 目录总体积 (运维机 40 G 盘)
META_STALE_WARN_H = META_PERIOD_H + STALE_GRACE_H          # 30h = 日备 + 余量
FULL_STALE_WARN_D = FULL_PERIOD_D + 3                      # 10 天 = 漏一个周日还不到阈值
FULL_STALE_CRIT_D = 3 * FULL_PERIOD_D                      # 21 天 = 连续漏三个周日

DEAD_WARN, DEAD_CRIT = 0.30, 0.60        # 死元组 / 活元组
# 2026-10-15 (owner 同意) 重校准: 40% / 70% → **80% / 95%**。
#   为什么原阈值不对 —— 帽现在是**帖评共用同一套**的"分档保留上限"本身 (方案A 把
#   "保留上限 = 取货帽"做成了**恒等式**) ⇒ 水位**越接近帽, 越说明"按设计留满了"**, 不是错位。
#   真正的"取货/保留口径错位"症状是 **拉了又删** —— 那已由 net_trend_alerts(连续净减)
#   与"删除 vs 取货"两条正面抓; 拿"用的多"当"错位"只会长期挂黄。
#   实测 2026-10-15: comment 52.9% (旧阈值下**每天** 🟡), 但同一时刻
#   `Fantasy` 存 794/帽 800、`FantasticFour` 存 1492/帽 1500 **都顶格** —— 全属设计内。
#   只有**接近或超过 100%** 才说明帽挡不住了 (清理没跟上 / 帽被改小没同步) → 那才该报。
WATER_WARN, WATER_CRIT = 0.80, 0.95      # 水位 / 政策天花板
CLEANUP_DAY_WARN = 500_000               # 单日删除量
CLEANUP_3D_WARN = 100_000                # 连续 3 日每日删除量
OVER_WINDOW_WARN = 2_000                 # 抽样 20 个最大 sub 的超窗未清行数
# 2026-10-15 (owner 定调): **逐日净变化**判据 —— "连续每天都是净减 = 问题; 上下浮动 = 稳态"。
# 轮转系统的健康形态是"出窗即删、进出相抵" ⇒ Δ 应在 0 附近**上下浮动**;
# **连续同向**才是"取货帽/保留帽错位"的形态。所以看方向连续性, 不看单日幅度。
NET_STREAK_WARN = 3                      # 连续 N 天同向净减 → 报


def _int(v) -> int:
    try:
        return int(v or 0)
    except Exception:  # noqa: BLE001
        return 0


def dead_tup_alerts(m: dict) -> list[tuple[str, str]]:
    """死元组比例 (帖 + 评)。m: {post/comment_live_tup, post/comment_dead_tup, av_workers}"""
    out = []
    for name, live_k, dead_k in (("post_store", "post_live_tup", "post_dead_tup"),
                                 ("comment_store", "comment_live_tup", "comment_dead_tup")):
        live, dead = _int(m.get(live_k)), _int(m.get(dead_k))
        if live + dead <= 0:
            continue
        ratio = dead / float(max(live, 1))
        if ratio < DEAD_WARN:
            continue
        lvl = "🔴" if ratio >= DEAD_CRIT else "🟡"
        extra = "" if (m.get("av_workers") or []) else " (且当前无 autovacuum worker 在跑)"
        out.append((lvl, "%s 死元组 %.0f%% (活 %s / 死 %s) — autovacuum 落后或被长事务挡住%s"
                    % (name, ratio * 100, format(live, ","), format(dead, ","), extra)))
    return out


def water_alerts(m: dict) -> list[tuple[str, str]]:
    """水位 ÷ 政策天花板。m: {post/comment_water_rows, ceiling_rows, caps_src}"""
    out = []
    ceil = _int(m.get("ceiling_rows"))
    if ceil <= 0:
        return out
    for name, key in (("post_store", "post_water_rows"), ("comment_store", "comment_water_rows")):
        water = _int(m.get(key))
        if water <= 0:
            continue
        ratio = water / float(ceil)
        if ratio < WATER_WARN:
            continue
        lvl = "🔴" if ratio >= WATER_CRIT else "🟡"
        out.append((lvl, "%s 水位占政策天花板 %.0f%% (%s / %s 行, 帽来源=%s) — "
                         "取货/保留口径可能又错位"
                    % (name, ratio * 100, format(water, ","), format(ceil, ","),
                       m.get("caps_src") or "?")))
    return out


def net_trend_alerts(net_days: list[dict],
                     streak_warn: int = NET_STREAK_WARN) -> list[tuple[str, str]]:
    """**逐日净变化**判据 (2026-10-15 owner 定调) —— 取代"单日删除量大小"当主判据。

    net_days: [{date, post, comment, post_out, comment_out}] 最近→最旧;
      · `post` / `comment` = 该日**行数净变化 Δ** (正=净增, 负=净减), 由相邻两天的
        `store_metrics` **精确值**相减得到;
      · `*_out` = 该日 cleanup 删除量 (run_log event='daily' 的 detail)。
      ⇒ **取货量 (gross) = 删除量 + Δ** —— 自洽, 且**完全不依赖 `fetched_at`**。

    判据 (owner 原话): **连续每天都是净减 = 问题; 上下浮动 = 稳态**。
      · **只在方向连续时才报** —— 轮转系统的健康形态是"出窗即删、进出相抵",
        Δ 应在 0 附近上下浮动。
      · 因此**不设"单日幅度"阈值** —— 幅度天然就大, 与健康无关 (那正是旧判据的病根)。

    ⚠️ 2026-10-21 补充: **连续净减有第三种解释 —— 正在收敛**。
      2026-09-16 owner 把保留规则从「保底」改成「上限」(超窗 OR 超 rank-cap 全删),
      存量超帽行要被逐日削掉, 这期间必然是连续净减。它是**设计收敛**, 不是口径错位。
      区分判据: **净减幅度是否在收窄**(最近一天 |Δ| < 最早一天 |Δ| × 0.8)。
        收窄  → 收敛中, 文案标"收敛过程, 继续观察", 仍报 🟡 但不下"错位"结论;
        未收窄 → 维持"连续同向 = 取货/保留口径疑似错位"。
      实测 2026-10-21: post_store 177 万行 / 27131 个 sub 中仅 1278 个超 300 条帽
      (95% 已收敛), 交付行受 `NOT EXISTS delivered_log` 保护不被删 ⇒ 该场景确为收敛尾部。

    ⚠️ 为什么不再拿 `fetched_at >= 24h` 当"采集量": 它量的是**幸存者**
      (取货后又被 rank-cap 删掉的不算), 而 `n_tup_ins` 量的是**取货量**。
      实测 2026-10-15: post 两者差 **6.7×** (951k vs 141k), comment 几乎相等 (56k vs 62k)
      —— 差值只出现在**清理最激进**的那张表上 ⇒ 拿幸存者当采集量必然低估,
      并让"删 ≫ 采"的假象**恒定成立**。
    """
    out: list[tuple[str, str]] = []
    if not net_days:
        return out
    for name, key in (("post_store", "post"), ("comment_store", "comment")):
        ser = [int(d.get(key) or 0) for d in net_days]
        streak = 0
        for v in ser:
            if v < 0:
                streak += 1
            else:
                break
        if streak < streak_warn:
            continue
        head = net_days[:streak]
        cum = sum(ser[:streak])
        dele = sum(int(d.get(key + "_out") or 0) for d in head)
        # max(0,·): out 与 Δ 理论上自洽 (取货=删除+Δ 恒 ≥0), 但若某天缺 store_metrics,
        #   Δ 会跨两天算 → 可能出现负"取货"; 夹到 0 免得报告里出现"取货 -93"这种怪数。
        ins = max(0, sum(int(d.get(key + "_out") or 0) + int(d.get(key) or 0) for d in head))
        # 2026-10-21: 连续净减有第三种解释 —— 正在收敛 (见 docstring)。
        #   判据: 最近一天的净减幅度比最早一天收窄 >=20% ⇒ 视为收敛过程, 不下"错位"结论。
        _newest, _oldest = abs(ser[0]), abs(ser[streak - 1])
        _converging = streak >= 2 and _newest > 0 and _newest < _oldest * 0.8
        _note = ("净减幅度在收窄 (%s → %s/天) — 形态符合「保留上限」改造的收敛过程, "
                 "继续观察: 幅度持续递减即非缺陷"
                 % (format(_oldest, ","), format(_newest, ","))) if _converging else \
                "连续同向且幅度未收窄 = 取货/保留口径疑似错位"
        out.append(("🟡", "%s **连续 %d 天净减** (合计 %s 行) — %s; 同期取货 %s / 删除 %s"
                    % (name, streak, format(cum, ","), _note,
                       format(ins, ","), format(dele, ","))))
    return out


def cleanup_trend_alerts(days: list[dict], intake_24h: int | None = None) -> list[tuple[str, str]]:
    """清理删除量趋势。days: [{ts, post, comment}] 最近→最旧 (只含带该字段的日子)。

    ⚠️ 2026-10-15 复核 —— 下面那段**前提已失效**:
      原文"实测 24h 新增评论 ~218 万 / 新增帖 ~30 万"是 2026-09-23 的值; 同口径实测今天为
      **评论 61,936 / 帖 140,764** (评论掉到 **1/35**)。原因已定性: 评论语料**已达保留帽稳态**
      (Fantasy 存 794 / 帽 800、FantasticFour 存 1492 / 帽 1500), 不是采集退化 ——
      见 docs/comment-store-water-and-cleanup-findings-2026-10-15.md §7.2。
      ⇒ "日删 X ≈ 正常 churn"这个结论**今天不再成立**; **主判据已移交 `net_trend_alerts`**
        (方向连续性: 连续净减=问题 / 上下浮动=稳态), 本函数退为**幅度留痕**。
    ⚠️ `intake_24h` 必须是**合计 gross 取货量**(帖+评) —— 分子是两表合计, 传单表的
      `comment_new_24h` 会因**量纲不一致**错报 (2026-10-15 修; 单位: ops_check 用"删除+Δ"算)。

    2026-09-23 (owner 让查这条 🟡): **删除量大本身不是缺陷信号** —— 我们是一个 3 万多 sub 的
    **轮转采集**系统: 实测 24h 新增评论 ~218 万条 / 新增帖 ~30 万条, post_store 保留 90 天、
    comment_store 保留 30 天, **出窗即删**。日删 50 万行 ≈ 轮转的正常 churn (实测 post_store
    里 >90 天的行 = **0**, comment_store 里 >30 天的行 = **0** —— 规则在正确工作)。
    所以判据改成**与采集量比**: 删除量 <= 采集量 × 1.2 → 记一句"正常 churn"(仍留痕), 只有删除量
    **明显超过**采集量 (语料在净减) 才真的是"取货帽/保留帽错位"。
    """
    out = []
    if not days:
        return out
    # ⚠️ 2026-10-15 (owner 同意): **删掉"单日删除量 > 50 万"这条** —— 轮转稳态下它**每天必响**
    #   (实测日删 1.4M), 纯幅度告警与健康无关 ⇒ 属于"长期挂黄 → 大家学会忽略黄色"的典型。
    #   幅度由下面两条更有信息量的判据覆盖: ① net_trend_alerts 的**方向连续性**
    #   ② 本函数的"删除 vs 取货"对照。
    if len(days) >= 3:
        trio = [(_int(d.get("post")) + _int(d.get("comment"))) for d in days[:3]]
        if all(t > CLEANUP_3D_WARN for t in trio):
            _avg = sum(trio) / 3.0
            _intake = _int(intake_24h) if intake_24h is not None else 0
            _seq = "/".join(format(t, ",") for t in trio)
            if _intake and _avg <= _intake * 1.2:
                # 2026-10-15: 降级为**信息项** (level="") —— 它说的是"正常 churn, 非帽错位",
                #   却挂着 🟡 每天进异常汇总。主判据已是 net_trend_alerts, 这条只需**留痕**。
                out.append(("", "连续 3 次清理删除量 > %s (%s) —— 但同期 24h 采集 %s 条, "
                                "**删除≈出窗轮转, 语料未净减** ⇒ 正常 churn, 非帽错位 "
                                "(真正要盯的是「连续净减」与「超窗未清」)"
                          % (format(CLEANUP_3D_WARN, ","), _seq, format(_intake, ","))))
            else:
                out.append(("🟡", "连续 3 次清理删除量都 > %s (%s) 且**明显超过采集量** "
                                  "(24h 采集 %s) — 取货帽与保留帽疑似又错位"
                            % (format(CLEANUP_3D_WARN, ","), _seq,
                               format(_intake, ",") if _intake else "?")))
        if all(t == 0 for t in trio):
            out.append(("🟡", "连续 3 次清理**零删除** — 保留规则可能失效 "
                              "(对 3 万多 sub 的语料连续 3 天零删除不正常)"))
    return out


def over_window_alert(m: dict) -> list[tuple[str, str]]:
    """抽样"超窗未清": 直接验证规则确实在删 (静默失效的正向探针)。"""
    n = _int(m.get("over_window_sampled"))
    subs = _int(m.get("over_window_subs"))
    if n < OVER_WINDOW_WARN:
        return []
    age = m.get("post_analyze_age_h")
    age_s = ("最近清理 %.1fh 前" % age) if isinstance(age, (int, float)) and age >= 0 else "清理时点未知"
    return [("🟡", "抽样 %d 个大 sub 里有 %s 行**超过保留窗未清** (%s) — "
                   "清理可能没跑, 或规则改了没生效"
            % (subs or 20, format(n, ","), age_s))]


def dump_alerts(m: dict) -> list[tuple[str, str]]:
    """备份分层是否在正常工作 (2026-09-17 owner "落地" 后新增)。

    m: {meta_last_age_h, full_last_age_d, meta_count, full_count,
        dump_dir_gb, latest_meta_mb, latest_full_mb, dump_dir,
        producer_status, producer_ts, producer_rc, producer_stage, producer_detail}
    为什么必须有这条: 分层把"语料不每日备"变成**常态**, 一旦周备静默停跑 (cron 挂了/权限变了),
    单看目录只会"看起来很正常" —— 直到真要恢复那天才发现只有元数据。

    2026-09-19 (备份静默事故): 上面那句"看起来很正常"真的发生了, 而且是**生产者**先死:
      业务机 cron 03:00 直接执行 /opt/vibedollar/ops/pg_backup.sh, 09-17 部署时丢了 +x
      → rc=126 "Permission denied", 死在第一行之前 (连 backup.log 都写不出来);
      运维侧只会"拉最新一份", 把 09-17 的旧文件原样抄进 09-18 的日期目录 → 快照照常生成。
      所以现在:
        ① 生产者**自报**状态 (`backup.status`, 由 pg_backup.sh 的 EXIT trap 写) 存在时
           **直接点名生产者失败** (🔴), 不再让人猜"备份可能没跑";
        ② 元数据过期的文案直接指向生产者 (cron 03:00 + backup.log + backup.status) ——
           "阈值"仍由周期推导 (见文件头 META_PERIOD_H), 但**真实失败照样报**。
    """
    # 门控: 只有**扫过 dump 目录**的调用方 (运维机 inspect.py) 才传这些指标 ——
    # 业务机 ops_check 看不到运维机的 dump, 不能因为这个报"没有 dump"。
    if not m.get("dump_dir"):
        return []
    out = []
    gb = float(m.get("dump_dir_gb") or 0)
    # ① 生产者自报状态 (2026-09-19): 有就直接点名, 无则退回"看 dump 龄"的间接判据。
    _pst = str(m.get("producer_status") or "").strip().upper()
    _pnote = ""
    if _pst == "FAIL":
        _pnote = (" (生产者自报 FAIL: stage=%s rc=%s %s)"
                  % (m.get("producer_stage") or "?",
                     m.get("producer_rc") or "?",
                     str(m.get("producer_detail") or "")[:80]))
        out.append(("🔴", "业务机备份**生产者失败** stage=%s rc=%s — 见业务机 "
                          "/opt/vibedollar/data/backups/backup.log 与 backup.status %s"
                    % (m.get("producer_stage") or "?",
                       m.get("producer_rc") or "?",
                       str(m.get("producer_detail") or "")[:80])))
    elif _pst and _pst not in ("OK", "RUNNING"):
        _pnote = " (生产者自报状态异常: %s)" % _pst
        out.append(("🟡", "业务机备份生产者自报状态异常: %s — 见 backup.status" % _pst))
    if gb >= DUMP_DIR_CRIT_GB:
        out.append(("🔴", "dump 目录 %.1f GB (>%.0fG) — 盘要满了, 检查分层是否生效/扩盘"
                    % (gb, DUMP_DIR_CRIT_GB)))
    elif gb >= DUMP_DIR_WARN_GB:
        out.append(("🟡", "dump 目录 %.1f GB (>%.0fG)" % (gb, DUMP_DIR_WARN_GB)))
    meta_h = m.get("meta_last_age_h")
    if meta_h is None:
        out.append(("🟡", "没有找到元数据 dump (每日备份可能没跑) — 生产者=业务机 cron "
                          "03:00 ops/pg_backup.sh%s" % _pnote))
    elif float(meta_h) > META_STALE_WARN_H:
        # 生产者自报 OK 时把矛头转向**拉取侧** —— 否则"生产者失败"这句会把排查引偏
        # (2026-09-19 实测: 生产者已修好、自报 OK, 而运维机还没拉起新 dump 的那一小时内,
        #  报告仍写着"生产者失败或没跑")。
        _who = ("生产者自报 OK ⇒ 问题在**运维机拉取侧** (scripts/ops/backup.sh: "
                "源过旧被按龄跳过? SSH 不通? rotate 提前删了?)"
                if _pst == "OK" else
                "**生产者**业务机 cron 03:00 /opt/vibedollar/ops/pg_backup.sh 失败或没跑: "
                "查业务机 data/backups/backup.log 与 backup.status")
        out.append(("🟡", "元数据 dump 已 %.0fh 未更新 (>%dh = 日备 %dh + 余量 %dh) — %s%s"
                    % (float(meta_h), META_STALE_WARN_H, META_PERIOD_H, STALE_GRACE_H,
                       _who, _pnote)))
    full_d = m.get("full_last_age_d")
    if full_d is None:
        out.append(("🟡", "尚无全量语料 dump — 周备 (%d 天/次) 从未跑过 "
                          "(只有元数据可恢复)" % FULL_PERIOD_D))
    elif float(full_d) > FULL_STALE_CRIT_D:
        out.append(("🔴", "全量语料 dump 已 %.0f 天未更新 (>%d = 连续漏 %d 个周日) — 周备停跑"
                    % (float(full_d), FULL_STALE_CRIT_D, 3)))
    elif float(full_d) > FULL_STALE_WARN_D:
        out.append(("🟡", "全量语料 dump 已 %.0f 天未更新 (>%d 天; 周备周期 %d 天)"
                    % (float(full_d), FULL_STALE_WARN_D, FULL_PERIOD_D)))
    return out


def judge(m: dict) -> list[tuple[str, str]]:
    """汇总判据 (顺序固定, 便于测试与阅读)。"""
    out: list[tuple[str, str]] = []
    out += dead_tup_alerts(m)
    out += water_alerts(m)
    # 2026-10-15 (owner 定调): **主判据**换成"逐日净变化的方向连续性"(net_trend_alerts) ——
    #   "连续净减=问题 / 上下浮动=稳态"。cleanup_trend_alerts 退为**幅度留痕**的辅助判据,
    #   且它比对的采集量改成 **合计 gross 取货量**(`intake_24h`, 由 ops_check 按"删除+Δ"算出)。
    #   原来传的是 `comment_new_24h` (**只有评论**), 而分子是 post+comment 合计 ⇒ 量纲错 3.3×。
    out += net_trend_alerts(m.get("net_days") or [])
    out += cleanup_trend_alerts(m.get("cleanup_days") or [], m.get("intake_24h"))
    out += over_window_alert(m)
    out += dump_alerts(m)
    return out
