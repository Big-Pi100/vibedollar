#!/usr/bin/env python3
"""V3 调度模块 (2026-08-19, V3 方案 §六里程碑 M7 后接入; review 修复: +词搜层)。

调度 (2026-09-09 v2.2 收敛后):
- 60s:   sub_pull.tick_once() — sub 自适应拉取 → post_store/comment_store
- daemon: 池外取货 worker (sub_pull_request 队列 — 清单驱动帖+评批量拉)
- 30min: product_match.run_product_pipeline — 订阅词表 × sub 清单匹配 (Q1
         彻底锚点; 池内清单 sub 语料 raw 入池) → lead_pool
- 30min: commitment_guard.guard — 缺口报告 (纯查询)
- 8h:    reserve_sync — 在池 sub delivered 分层 (deep 90d / high / low)
- 每日:  通知 + 回灌聚合 + 清理 (按 tier) + FTS 重建 + 承诺报告
- 退役 (2026-09-09): 词搜腿 C-2 / sub_discovery 自动拉 S2 / comment_enrich
  (按帖拉评论, 双通道取代) / 热度腿 S1 / rollback+行业 retire+换血+扩词。
- **已删除 (2026-09-21)**: `pipeline/sub_discovery.py` 整个模块 + `--discover` CLI ——
  它的自动腿 09-09 就退役了, 剩下的是"人工触发机械选 sub"; owner 定调: 选 sub 只能是
  **agent 从目录里搜**(vibe_sub_catalog / vibe_sub_search)**或客户手动指定**,
  服务端不抽词、不代选。表 `sub_discovery_log` 作为历史留痕保留 (代码已无消费者)。
- (v2.2 边界: 服务端零语义决策 — 词表/清单/评分/退役 agent; 拉取管理后端)

CLI: python -m vibedollar_v2.v3_scheduler --once / --pipeline / --fresh-kw /
     --daily / --reserve / --daemon  (--comments 保留手动)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import sys
import time
from pathlib import Path

# 2026-09-09 (C-2): 词搜腿退役 — 以下常量原服务 run_word_searches, 已无消费者
# WORD_SEARCH_INTERVAL = 7200  # 词搜 2h (2026-08-25 C 修复: 词搜=低频补充
#                                 #   定位 — 帖驱动主路径 30min 已够新候选)
# WORD_SEARCH_BUDGET = 5       # 每轮最多搜 5 词 (2026-08-25 C 修复: 40 词×3sub=120
#                                 #   请求全撞 429 阻塞调度 — 帖驱动主路径下词搜低频补充)
#                                 #   用量仅 0.2% — 10 词/轮是性能保守非成本; 4x 消化 3410 积压)
# WORD_SEARCH_LIMIT = 10       # 每词最多 10 条入库
# 2026-09-03 (评论线索恢复): 原 C1 评论常量 (COMMENT_ANCHOR_SUBS 3 /
# COMMENT_SEARCH_LIMIT 5 / COMMENT_SEARCH_DAYS 30) 移除 — 评论采集改
# comment_enrich (COMMENT_BATCH) — 见调度段 3c

ROOT = Path(__file__).parent.parent  # = 仓库根 (v3_scheduler 位于 vibedollar_v2/
# 下 — parent.parent = 仓库根 — .env/prompts 都在仓库根 — 2026-09-03 F7 注释修正)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

from pipeline.config import Config

# 1.4 (2026-09-02 audit 修复): mailer 顶部导入 — 原 check_lead_notifications
# 内 `from mailer import ...` 每次失败静默吞 (except
# Exception 无日志 → ok=False → notification_log 永空 — 订阅用户收不到就绪
# 通知且无人知晓原因)。模块级导入: 失败立即显式告警 (启动即暴露 — 不静默)。
# 2026-09-12: 导入改为 send_lead_digest (每账号每天 1 封汇总)。
try:
    from mailer import send_lead_digest, send_mail as _mailer_send_mail
    _MAILER_OK = True
except Exception as _m_err:  # noqa: BLE001 — 邮件模块缺失不阻断调度 — 显式记录
    _MAILER_OK = False
    _MAILER_ERR = f"{type(_m_err).__name__}: {str(_m_err)[:120]}"
    print(f"[v3-scheduler] ⚠️ mailer 导入失败 (通知功能停用): {_MAILER_ERR}")
    send_lead_digest = None
    _mailer_send_mail = None

PIPELINE_INTERVAL = 1800     # 产品侧匹配打分 30min
DAILY_INTERVAL = 86400       # 换血/承诺 每日
# 2026-09-23 (owner: "要"): 触达发现从"挂在 daily(24h)"改成**真 6 小时**一次 ——
#   文档一直写"每 6 小时按用户名发现", 实现却只在 daily 段跑 → 实际每天一次。
MONITOR_INTERVAL = 6 * 3600  # 触达发现/存活复查 6h
RESERVE_INTERVAL = 8 * 3600  # 2026-09-03: 双轨储备名单巡检 8h (用户定稿)
RUN_LOG_KEEP_DAYS = 30       # 2026-09-13 (owner 定调 ①): run_log 日清保留天数
                             # (纯观测日志; 巡检只读每 event 最新一条 — 30 天够回溯)
# 2026-09-21: DISCOVERY_LIMIT 已删 —— 唯一消费者是下面那段退役的 B3 自动拉 (整段注释)。
COMMENT_BATCH = 10           # 2026-09-03 (评论线索恢复): 每轮富集帖数上限
                             # (Arctic link_id ≤10 请求/30min — comment_fetch_log 去重)
# V2 复兴阶段 2 (用户 review P1-1 修复建议): 词驱动循环硬超时 —
# 对齐词搜 R8/backfill 300s; 超时未处理订阅下轮继续 (scored_posts 断点防重)
PIPELINE_TIMEOUT_SEC = 300
# 2026-09-07 (新建订阅即时匹配): 新词表插队检测间隔 — 每 60s 主循环检查
# "词表比 last_run 新的订阅" (新建/重建/扩词后不等 30min 轮, 立即匹配入池)。
# 依据 (用户核实): pipeline 已纯 PG (不碰 ArcticShift — 08-25 死锁根因已解耦),
# 单订阅匹配实测均值 0.8s — 插队成本可忽略; 40 订阅 30min 轮全量 ~32s 不变。
FRESH_KW_INTERVAL = 60
# 2026-09-19 (§b1): 未判定超时释放的调度间隔 —— 与 FRESH_KW 同轮询内做, 但只
# 每 10min 真跑一次 (窗口越小 → 双端 pending 口径越一致; 越大 → 越省 DB)。
RELEASE_INTERVAL = 600
# 2026-10-18 (方案 B): 帖子热度刷新节拍 — 30min 一轮, 单轮 100 条 (2 次请求)。
# 与取货腿共享 ArcticShift 配额, 所以撞过 429 时本腿自动跳过 (heat_refresh 内部判)。
# 2026-10-19: 1800 -> 900。aging 队列(全库 48-72h)实测 38,206 条/天 = 1,592/h，
#   BATCH=500 x 4 轮/h = 2,000/h 才追得上。仍只占 15min 窗口的 ~1%。
HEAT_REFRESH_INTERVAL = 900

# 2026-10-18 晚 (owner: "修复要全量 sub 覆盖"): 全量评论轮转腿。
#   背景: tick 评论腿 + 评论锚点名单只有 ~284 个 sub(订阅面)。实测 7 天内
#     · 帖面 15,686 / 41,837 sub 有入库
#     · 评论面 738 / 55,709 = 1.3%  <- 其余只在"低于分档帽"时被 P2 补一次, 补满即停
#   本腿拿「我们已有帖的 sub」当轮转名单(SEED 进 comment_pull_state), 按 last_pull_at
#   最久优先挑 N 个, 用与 tick 腿同一套 asc + 内容时间水位拉一页。
#   预算: 25 个 / 5 分钟 = 300 请求/小时 (~现有负载 1,400/h 的 +21%); 41,837 一轮约 5.8 天。
COMMENT_SWEEP_INTERVAL = 300
COMMENT_SWEEP_PER_RUN = 25
# 2026-09-07 (负载自适应): PG 忙度门控 — 轮间隔动态延长。2 核 VPS,
# 30min 轮 ~32s 占 11% 余量大; loadavg(1min) > 阈值 (2核×125%) → 下轮 ×2
# (封顶 MAX); load < 恢复线 → 回 30min。插队单跑 (<1s) 不受门控影响。
LOAD_HIGH = 2.5            # loadavg 1min > 2.5 → 延长
LOAD_LOW = 1.0             # loadavg < 1.0 → 恢复 30min
PIPELINE_INTERVAL_MAX = 7200  # 延长封顶 2h
PIPELINE_INTERVAL_BASE = 1800


def _cfg() -> Config:
    env = {}
    env_path = ROOT / ".env"  # .env 在仓库根 (vibedollar 根), 非上级
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    # F7 (2026-09-03): prompt_dir 原 ROOT.parent/"prompts" = /opt/prompts (不存
    # 在) — VPS 实证调度器进程内一切 cfg 驱动 LLM (B3 discover M-sub) 抛
    # FileNotFoundError 静默挂 (CLI 直测用显式 /opt/vibedollar/prompts 才正常)。
    # ROOT = 仓库根 (file parent.parent) → prompts 在仓库根 — 与 mcp_server/
    # product_match (ROOT/"prompts") 对齐。
    return Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                  prompt_dir=ROOT / "prompts")


# R35 (V2 复兴阶段 1-b): 帖驱动降频间隔 (3h — 词驱动主路径下行业
# 词候选补充级 — 每 3h 或新订阅/新映射触发)
# V2 复兴阶段 2-B1 (2026-08-27 用户确认): 数据管道并重 — 帖驱动提升为
# 常规路径 1h (pd_cursor 增量断点 + 300s 硬超时已就绪; 30min 与词驱动
# 同频会让 PG tsv 峰值叠加, 1h 保守起步, 观察负载后可再收紧到 1800)
POST_DRIVEN_INTERVAL = 3600
_last_pd_ts = 0.0


def run_pipelines(cfg) -> dict:
    """产品侧管线: 全部 active 订阅匹配打分 → lead_pool。

    2026-08-25 P4: PG 模式走帖驱动 (post_driven_match — 帖 tsvector @@ 行业词),
    SQLite 模式保持词驱动 (product_match)。

    V2 复兴阶段 2-B (用户 review R35 P1 修复): 执行顺序 = 词驱动循环在前
    (Plan C LLM 打分优先入池 — 质量优先主路径), 帖驱动降频在后 (只补行业词
    命中但专属词未覆盖的帖 — ON CONFLICT DO NOTHING 不覆盖已打分候选)。
    原顺序 (帖驱动先入池) → 词驱动打分版本被 UNIQUE(sub_id,url) 去重丢弃 +
    每轮重复打分已入池帖 (LLM 成本浪费)。

    V2 复兴阶段 2 (用户 review P1-1 修复建议): 词驱动循环 5min 硬超时
    (PIPELINE_TIMEOUT_SEC, 对齐词搜/backfill 300s) — 超时 break, 剩余订阅
    计入 skipped (下轮继续; scored_posts 已评分帖断点防重, 无重复打分)。
    """
    from vibedollar_v2.pipeline import product_match, sub_pull
    from vibedollar_v2.pipeline.db import is_pg
    global _last_pd_ts
    _pd_ran = False
    c = sub_pull._conn()
    try:
        # 2026-08-31 营销优先排序 (用户 review 观察点2): 营销订阅 (mkt key —
        # 端到端验证候选源) 排最前 — 5min 超时内优先处理; 普通订阅顺序后移
        # 但 30min 一轮 + scored_posts 断点 — 总会处理无丢失。
        subs = c.execute(
            "SELECT id FROM product_subs WHERE status='active' "
            "ORDER BY (api_key LIKE 'vibedollar_mkt_%') DESC, id").fetchall()
    finally:
        c.close()
    # 1. 词驱动循环在前 (Plan C 打分优先 — 主路径质量)
    # V2 复兴阶段 2 (用户 review P1-1 修复建议): 词驱动循环加 5min 硬超时
    # (对齐词搜/backfill 300s) — 超时未处理的订阅下轮继续 (scored_posts
    # 天然断点: 已评分帖不重评 — 无重复打分/无重复入池)
    results = []
    skipped: list[int] = []
    _t0 = time.time()
    for (sid,) in subs:
        if time.time() - _t0 > PIPELINE_TIMEOUT_SEC:
            skipped.append(sid)
            break
        try:
            r = product_match.run_product_pipeline(sid, cfg)
            # 同步订阅累计线索数 (2026-09-03 用户: 累计恒 0 —
            # product_match 入池后从不更新 product_subs.total_leads)
            try:
                product_match.sync_total_leads(sid)
            except Exception as _e:  # noqa: BLE001
                print(f"[v3-scheduler] sync total sub={sid} 失败: {_e}")
            results.append(r)
        except Exception as e:  # noqa: BLE001
            results.append({"sub_id": sid, "ok": False, "err": str(e)[:80]})
    if skipped:
        print(f"[v3-scheduler] 词驱动循环 {PIPELINE_TIMEOUT_SEC}s 超时 — "
              f"剩余 {len(skipped)} 订阅下轮继续")
    # 2. 帖驱动降频在后 (R35 review P1 修复: 只补词驱动未覆盖 — 行业词命中
    #    但专属词未匹配的帖; by_sub 回馈 sub_feedback 正反馈闭环)
    # 2026-08-28 用户拍板停用 (见 docs/sub138-score-investigation-20260828.md):
    #   行业词入池违背 V2 复兴定调 — 行业词机制需数据基础 (≥10万条评分-交付)
    #   阶段 3 重建。停用帖驱动 backfill 入池 + by_sub 回馈; 词驱动主路径
    #   /sub_pull/commitment_guard 不受影响。post_driven_match.py 保留
    #   (脚本可手动调用回退), 仅调度停用。
    if False and is_pg():
        _now_t = time.time()
        if _now_t - _last_pd_ts > POST_DRIVEN_INTERVAL:
            _last_pd_ts = _now_t
            _pd_ran = True
            try:
                from vibedollar_v2.pipeline import post_driven_match, feedback
                pd_r = post_driven_match.backfill(limit=100000)
                # V2 复兴阶段 2-B2: 帖驱动命中 sub 健康信号回馈 sub_feedback
                # (sub_pull 自适应提频的依据 — 行业词管道发现活跃 sub → 更勤拉
                # → 更多新帖 → 帖驱动再命中, 正反馈闭环; record_sub 幂等累加)
                _n_fb = 0
                for _sub, _n in (pd_r.get("by_sub") or {}).items():
                    try:
                        feedback.record_sub(norm_sub(_sub), _n,
                                            pool_empty=False)
                        _n_fb += 1
                    except Exception:  # noqa: BLE001 — 单 sub 回馈失败跳过
                        pass
                if _n_fb:
                    print(f"[v3-scheduler] 帖驱动 by_sub 回馈 {_n_fb} sub")
            except Exception:  # noqa: BLE001 — 帖驱动失败不影响词驱动
                pass
    # 2026-08-20 修复: last_run_at 死字段 — 回写 (消除"调度停滞"误判源,
    # 测试报告 6.3: last_run 冻结 08-19 但管线在跑 = 字段没人更新)
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        c = sub_pull._conn()
        try:
            for (sid,) in subs:
                c.execute("UPDATE product_subs SET last_run_at=? WHERE id=?",
                          (now_str, sid))
            c.commit()
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        pass
    pooled = sum(r.get("pooled", 0) for r in results if r.get("ok"))
    return {"subs": len(subs), "pooled": pooled,
            "skipped": len(skipped), "skipped_ids": skipped[:20],
            "mode": "word-driven" + ("+post" if _pd_ran else ""),
            "detail": results}


# ── 2026-09-07 (新建订阅即时匹配): 新词表插队检测 ──────────
# 用户核实: pipeline 纯 PG (不碰 ArcticShift — 08-25 死锁根因已解耦) —
# 词表刚生成 (新建/重建/扩词) 的订阅不该等下一轮 30min, 应立即匹配入池。
# 检测 = product_keywords 有比 product_subs.last_run_at 更新的 active 词
# (词表比上次运行新 → 未匹配过); 命中即单订阅跑 (实测均值 0.8s, 可忽略)。
def run_fresh_kw_subs(cfg) -> dict:
    """新词表订阅即时匹配 (每 60s 主循环检查, 命中即跑)。

    返回 {ran: [sub_id...], detail}。幂等: 跑完 sync_total_leads 更新
    last_run_at → 下 tick 不再命中 (新建/重建/扩词都自动覆盖)。
    """
    from vibedollar_v2.pipeline import sub_pull, product_match
    c = sub_pull._conn()
    try:
        rows = c.execute(
            "SELECT ps.id, ps.product_id FROM product_subs ps "
            "JOIN product_keywords pk ON pk.product_id = ps.product_id "
            "WHERE ps.status='active' AND ps.product_id > 0 "
            "AND pk.status IN ('active','monitor') "
            "GROUP BY ps.id, ps.product_id, ps.last_run_at "
            "HAVING (ps.last_run_at = '' OR ps.last_run_at IS NULL "
            "        OR MAX(pk.created_at) > ps.last_run_at) "
            "ORDER BY ps.id LIMIT 10", ()).fetchall()
    finally:
        c.close()
    if not rows:
        return {"ran": 0, "detail": []}
    ran, detail = 0, []
    for sid, pid in rows:
        try:
            r = product_match.run_product_pipeline(sid, cfg)
            try:
                product_match.sync_total_leads(sid)
            except Exception:  # noqa: BLE001
                pass
            ran += 1
            detail.append({"sub_id": sid, "product_id": pid,
                           "matched": r.get("matched", 0),
                           "pooled": r.get("pooled", 0)})
        except Exception as e:  # noqa: BLE001 — 单订阅失败不影响其他
            detail.append({"sub_id": sid, "err": str(e)[:80]})
    return {"ran": ran, "detail": detail}


# ── 2026-09-24 新帖即时匹配 (owner: "互动最关键的是帖子发出后 10 分钟内, 抢占交互的新鲜创口") ──
# 数据源侧我们**已经**够快: 全站最新帖入库 0.3 分钟; 在订阅的 188 个 sub 里, 命中活跃关键词
#   且"发帖 10 分钟内"就到手的 = **13 条/小时**。慢的是"匹配轮 + 交付排队":
#   订阅管线约 **22.5 分钟一轮** (实测 64 次/24h), 新帖最坏等 22 分钟才进池。
# 本腿每 FRESH_POST_INTERVAL 秒检查一次: 谁家订阅的 sub 里刚冒出新帖 (≤ TRIGGER_WINDOW),
#   就立刻跑该订阅的管线 (纯 PG, 均值 0.8s) → 发帖→进池 从 ~22 分钟压到 ≤1 分钟。
# 幂等与冷却: 管线自身有 scored_posts 防重; 跑完 sync_total_leads 前移 last_run_at →
#   同一订阅 MIN_GAP 内不会重跑 (与 run_fresh_kw_subs 同一套机制)。
FRESH_POST_INTERVAL = 60          # 检测节拍 (秒)
FRESH_TRIGGER_WINDOW_SEC = 1800   # 只认"发帖 ≤30 分钟"的新帖 (更老的等常规轮, 不抢资源)
FRESH_TRIGGER_MIN_GAP_SEC = 180   # 同一订阅两次触发的最小间隔
FRESH_TRIGGER_MAX_SUBS = 10       # 单次最多跑几个订阅 (与 run_fresh_kw_subs 同量级)


def run_fresh_post_subs(cfg) -> dict:
    """新帖即时匹配 —— 订阅的 sub 里出现"刚发的帖"就立刻跑该订阅管线。

    返回 {ran: [sub_id...], detail}; 失败单订阅不影响其他 (逐条 try)。
    """
    from vibedollar_v2.pipeline import sub_pull, product_match
    now = time.time()
    _gap_before = time.strftime("%Y-%m-%d %H:%M:%S",
                                time.localtime(now - FRESH_TRIGGER_MIN_GAP_SEC))
    c = sub_pull._conn()
    try:
        rows = c.execute(
            "SELECT DISTINCT ps.id, ps.product_id FROM product_subs ps "
            "JOIN product_sub_list psl ON psl.sub_id = ps.id "
            "JOIN post_store p ON lower(p.sub) = lower(psl.sub) "
            # 2026-09-24 (养号归一化深度 2): 养号订阅也要吃这条腿 —— 它 product_id=0, 靠
            #   track_type 识别; 养号帖同样"越新越值钱"(刚发的帖最容易拿到赞)。
            "WHERE ps.status='active' AND (ps.product_id > 0 OR ps.track_type='warmup') "
            "  AND COALESCE(p.created_utc, 0) >= ? "
            "  AND (COALESCE(ps.last_run_at, '') = '' OR ps.last_run_at <= ?) "
            "LIMIT ?",
            (int(now) - FRESH_TRIGGER_WINDOW_SEC, _gap_before,
             FRESH_TRIGGER_MAX_SUBS)).fetchall()
    finally:
        c.close()
    if not rows:
        return {"ran": 0, "detail": []}
    ran, detail = 0, []
    for sid, pid in rows:
        try:
            r = product_match.run_product_pipeline(sid, cfg)
            try:
                product_match.sync_total_leads(sid)
            except Exception:  # noqa: BLE001
                pass
            ran += 1
            detail.append({"sub_id": sid, "product_id": pid,
                           "matched": r.get("matched", 0), "pooled": r.get("pooled", 0)})
        except Exception as e:  # noqa: BLE001 — 单订阅失败不影响其他
            detail.append({"sub_id": sid, "err": str(e)[:80]})
    return {"ran": ran, "detail": detail}


def _loadavg_1min() -> float:
    """系统 loadavg 1min (0.0 读取失败 — 不触发门控)。"""
    try:
        with open("/proc/loadavg") as f:
            return float(f.read().split()[0])
    except Exception:  # noqa: BLE001
        return 0.0


# ── 候选积压邮件通知 (2026-08-20 用户定稿 v2) ──────────
NOTIFY_MIN_LEADS = 100     # 候选 ≥ 100 才通知 (10 太低 → 100, 用户定稿)
NOTIFY_COOLDOWN_DAYS = 1   # 每**账号**每天最多 1 封汇总 (2026-09-12 owner 定调:
                           # 原每订阅一封 → 多订阅账号一天好几封, 改为账号级汇总)


def check_lead_notifications() -> dict:
    """每日检查: **每账号每天 1 封汇总** (2026-09-12 owner 定调)。

    规则:
    - 每账号: 把它当天"未领取候选 ≥ NOTIFY_MIN_LEADS"的订阅汇总成一封邮件
      (原实现是每订阅一封 → 3 个订阅就是每天 3 封, 太吵);
    - 去重: notification_log 按 (api_key, week=当天) **账号级**判重 —— 当天已发过
      该账号就整账号跳过 (子订阅行照记, 保留明细);
    - api_keys.notify_leads=0 跳过 (用户可在 app 侧栏开关里改);
    - cancelled 订阅不通知。

    返回 {"sent": 发出的邮件数(=账号数), "subs": 覆盖订阅数,
          "skipped": 跳过的账号数, "failed": 失败账号数}
    """
    from vibedollar_v2.pipeline import sub_pull
    c = sub_pull._conn()
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key TEXT NOT NULL,
            sub_id INTEGER NOT NULL,
            n_leads INTEGER DEFAULT 0,
            week TEXT DEFAULT '',
            sent_at TEXT DEFAULT '',
            UNIQUE(api_key, sub_id, week))""")
        day = time.strftime("%Y-%m-%d")  # week 列语义 = 日期 (每天去重)
        subs = c.execute(
            "SELECT s.id, s.product, s.api_key, u.email, COALESCE(u.notify_leads,1) "
            "FROM product_subs s JOIN api_keys u ON u.api_key = s.api_key "
            "WHERE s.status='active'").fetchall()
        # 先按账号聚合当天达标的订阅 (n_new ≥ 阈值)
        by_acct: dict = {}
        for sid, product, api_key, email, notify_on in subs:
            if not notify_on or not email:
                continue
            n_new = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? AND status='new'",
                (sid, api_key)).fetchone()[0]
            if n_new < NOTIFY_MIN_LEADS:
                continue
            by_acct.setdefault(api_key, {"email": email, "items": []})["items"].append(
                (product, n_new, sid))
        sent, skipped, failed = 0, 0, 0
        for api_key, acct in by_acct.items():
            items = sorted(acct["items"], key=lambda x: -x[1])
            # 账号级去重: 当天已发过 → 整账号跳过
            seen = c.execute(
                "SELECT 1 FROM notification_log WHERE api_key=? AND week=? LIMIT 1",
                (api_key, day)).fetchone()
            if seen:
                skipped += 1
                continue
            if not _MAILER_OK:
                failed += 1
                if not getattr(check_lead_notifications, "_warned", False):
                    print(f"[v3-scheduler] ⚠️ 通知邮件跳过: {_MAILER_ERR} "
                          f"(acct {api_key[:16]}…, {len(items)} 个订阅)")
                    check_lead_notifications._warned = True
                continue
            try:
                ok = send_lead_digest(acct["email"], [(p, n) for p, n, _ in items])
            except Exception as _e:  # noqa: BLE001 — 发信失败记录原因
                failed += 1
                print(f"[v3-scheduler] ⚠️ 通知发送异常 acct {api_key[:16]}…: "
                      f"{type(_e).__name__}: {str(_e)[:120]}")
                continue
            if ok:
                # 每个达标订阅记一行 (保留明细); 账号级判重看上表
                for _p, _n, _sid in items:
                    c.execute(
                        "INSERT OR IGNORE INTO notification_log "
                        "(api_key, sub_id, n_leads, sent_at, week) VALUES (?,?,?,?,?)",
                        (api_key, _sid, _n, time.strftime("%Y-%m-%d %H:%M:%S"), day))
                sent += 1
            else:
                failed += 1
                print(f"[v3-scheduler] ⚠️ 通知发送返回 False (acct {api_key[:16]}…, "
                      f"{len(items)} 个订阅) — SMTP 未配置或失败 (邮件功能降级)")
        c.commit()
        return {"sent": sent, "subs": sum(len(a["items"]) for a in by_acct.values()),
                "skipped": skipped, "failed": failed}
    finally:
        c.close()


def prune_run_log(days: int = RUN_LOG_KEEP_DAYS) -> int:
    """run_log 日清 (2026-09-13 owner 定调 ①): 删 `ts < now-days` 的行, 返回删除数。

    原实现**从不清理** → 实测 15.9 万行 / 54 MB, 按 ~7k 行/天 → 一年约 250 万行 /
    900 MB。run_log 是**纯观测日志** (巡检只读每个 event 的最新一条), 30 天足够回溯。
    分批删 (每批 2 万, 上限 30 批 = 60 万行/次) —— 与清理同款"不长时间占锁"纪律,
    且可被 CLI/巡检单独调用验证。
    """
    cut = time.strftime("%Y-%m-%d %H:%M:%S",
                        time.localtime(time.time() - int(days) * 86400))
    n = 0
    c = db_conn()
    try:
        for _ in range(30):
            cur = c.execute(
                "DELETE FROM run_log WHERE id IN "
                "(SELECT id FROM run_log WHERE ts < ? LIMIT 20000)", (cut,))
            k = int(getattr(cur, "rowcount", 0) or 0)
            c.commit()
            n += k
            if k < 20000:
                break
    finally:
        c.close()
    return n


def run_daily(cfg) -> dict:
    """每日: 邮件通知 + 回灌消费(只聚合 avg_score) + 清理 + FTS 重建 + 词池恢复
    + 承诺检查报告。自动词表决策 (rollback/行业 retire/F2/F3/decide/扩词) 已全
    停用收归 agent (2026-09-08 裁决⑥ + 2026-09-09 职责边界收口)。"""
    from vibedollar_v2.pipeline import sub_pull, word_optimizer
    # 2026-08-21 Review K1 修复: run_daily 内 run_log import
    # (audit 可观测化加的调用, 原顶部未导入 → NameError → daily 链断裂)
    from vibedollar_v2.pipeline import run_log
    c = sub_pull._conn()
    try:
        subs = c.execute(
            "SELECT id, product, api_key FROM product_subs WHERE status='active'").fetchall()
    finally:
        c.close()
    # -2.9. **可观测 karma 每日快照** (2026-09-24 owner: "能监控账号的 karma 值变化吗" → 批 1+2):
    #   账号总 karma 抓不到 (官方 about.json 对本机 403; 档案那套是 2025-03 的一次性快照),
    #   所以每天把**我们观测到的赞** (养号 + 触达评论 score 之和 = karma 增长下界) 记一笔,
    #   让"养号到底有没有把这个号养起来"有曲线可看 (见 pipeline/karma_obs.py)。
    try:
        from vibedollar_v2.pipeline import karma_obs as _ko
        _ks = _ko.daily_snapshot_all()
        if _ks.get("written"):
            run_log.log("karma_obs", True, "accounts=%s written=%s"
                        % (_ks.get("accounts"), _ks.get("written")))
            print("[v3-scheduler] daily: karma 观测快照 %s 个账号 (新记 %s 条)"
                  % (_ks.get("accounts"), _ks.get("written")))
    except Exception as e:  # noqa: BLE001 — 快照失败不影响 daily
        run_log.log("karma_obs", False, str(e)[:160])
    # -2.11. **库存精确值** (§3.42 后续): 巡检要精确的库存/覆盖/时间基准, 但那些是全表聚合
    #   (~105s / 1,265 万行) —— 放进每小时巡检会吃光 240s 预算。所以每天算一次落 run_log,
    #   巡检读缓存值 + 标注计算时刻 (过旧标 🟡, 不拿估算冒充精确)。
    try:
        from vibedollar_v2.pipeline import metrics as _mx
        _sm = _mx.store_metrics_exact()
        run_log.log("store_metrics", True,
                    "comment_rows=%d subs=%d post_rows=%d zero=%d total=%d pct=%s dur=%s"
                    % (_sm["comment_rows"], _sm["comment_subs"], _sm["post_rows"],
                       _sm["created_zero"], _sm["created_total"], _sm["created_zero_pct"],
                       _sm["duration_s"]))
        print("[v3-scheduler] daily: 库存精确值 comment=%d sub=%d post=%d (%.1fs)"
              % (_sm["comment_rows"], _sm["comment_subs"], _sm["post_rows"], _sm["duration_s"]))
    except Exception as e:  # noqa: BLE001 — 库存统计失败不影响 daily
        run_log.log("store_metrics", False, str(e)[:160])
    # -3. 候选积压邮件通知 (用户定稿: "有 N 个新客户正在等你")
    try:
        notif = check_lead_notifications()
        if notif.get("sent"):
            print(f"[v3-scheduler] daily: 邮件通知 {notif['sent']} 封 "
                  f"(覆盖 {notif.get('subs', 0)} 个订阅)")
    except Exception as e:  # noqa: BLE001
        notif = {"err": str(e)[:80]}
    # -3.4. 行业映射兜底 — 2026-09-05 (P3 后端去 LLM) 已停用:
    # run_unmapped 是服务端 LLM 分类 (api.deepseek.com) — 其产出
    # product_industries 仅被已停用的帖驱动 (post_driven_match if False)
    # 消费 — 每日 ≤5 次 LLM 纯浪费。保留表与离线脚本 (可手动跑)。
    # -3.3b. 行业词优化 --retire — 2026-09-09 (职责边界收口) 停用自动执行:
    # 行业词表 (industry_keywords) 的唯一消费方 post_driven_match 已停用
    # (if False) — 每日 --retire 是无人消费表的空跑残留。后端职责 = sub 拉取
    # 管理 + PG 搜索 + 状态统计; 词表生命周期 (含行业词) 归 agent。函数保留
    # 可手动调 (离线脚本)。
    # try:
    #     import subprocess as _sp
    #     _sp.run(["/opt/vibedollar/venv/bin/python",
    #              "/opt/vibedollar/scripts/industry/optimize_industry_words.py",
    #              "--retire"], timeout=120, capture_output=True)
    # except Exception:  # noqa: BLE001 — 行业词优化失败不影响 daily
    #     pass
    # -3.4b. 滚动清理接线 (R23 2026-08-26: cleanup_expired 仅 __main__
    # 手动调用从未每日调度 → post_store 主表只增不删; comment_store
    # 词搜索恢复后持续写入无清理; word_queue ref=0 failed 永久残留)
    # 2026-09-09 (C-2): word_queue 清理随词搜腿退役停用 (队列无消费者排期,
    # agent 加词仍联动 ref_count — 表保留, 不再每日维护删除)
    n_post, n_comm = 0, 0                              # 2026-09-17: 清理计数要进 run_log
    try:
        from vibedollar_v2.pipeline import post_store
        n_post = post_store.cleanup_expired()          # post_store 30/90 天 + 档位帽
        n_comm = post_store.cleanup_comments(90)       # comment_store 30/90 天 + 同档位帽
        # R23b (2026-08-26 复评): 独立连接 — 原 c 是 sub_pull._conn()
        # 已 close (175 行) → word_queue 清理每次抛被 except 吞 (从未
        # 生效 — ref=0 failed 继续累积 1503+) → 用 word_pool._conn()
        # _wc = word_pool._conn()
        # try:
        #     _n_del = _wc.execute(
        #         "DELETE FROM word_queue WHERE status='failed' AND ref_count=0 "
        #         "AND created_at < ?",
        #         (time.strftime("%Y-%m-%d %H:%M:%S",
        #                        time.localtime(time.time() - 7 * 86400)),)).rowcount
        #     _wc.commit()
        # finally:
        #     _wc.close()
        if n_post or n_comm:
            print(f"[v3-scheduler] daily: 清理 post_store={n_post} "
                  f"comment_store={n_comm}")
        # 2026-09-17 (owner "1、加"): 清完**顺手普通 VACUUM** —— autovacuum 触发线 ~88 万死元组
        #   (50+0.2×4.4M), 而日清理只删 7-8 万 → 要攒到 ~1.2 GB 才回收。不收的话只是占盘,
        #   但"删了不还"会让水位/盘的口径虚高。**绝不 VACUUM FULL** (锁全表)。
        if n_post or n_comm:
            try:
                _vac = post_store.vacuum_corpus()
                if not _vac:
                    print("[v3-scheduler] daily: VACUUM 未执行 "
                          "(非 PG 模式 或 被守卫拦下 —— 见 post_store.vacuum_corpus)")
                for _t, _v in (_vac or {}).items():
                    if _v:
                        print(f"[v3-scheduler] daily: VACUUM {_t}: 死元组 "
                              f"{_v['dead_before']} → {_v['dead_after']} ({_v['sec']}s)")
            except Exception as _ve:  # noqa: BLE001 — 回收失败不影响 daily
                print(f"[v3-scheduler] daily: VACUUM 跳过 ({str(_ve)[:60]})")
    except Exception as _ce:  # noqa: BLE001 — 清理失败不影响 daily
        print(f"[v3-scheduler] daily: 清理跳过 ({str(_ce)[:60]})")
    # -3.4c. ① 评论锚点刷新 —— **已改由 tick 内接续执行** (sub_pull._comment_step,
    # 每 20 轮 1 个 sub, 与 post 拉取同线程前后执行)。
    # 为什么不放 daily: scheduler_loop 是**单线程** while 循环 (pull 60s /
    # pipeline 30min / daily 24h 全内联) — 在 daily 里跑 60 个 sub 的评论拉取会把
    # post 拉取与管线一起卡住 30-60 分钟 (owner 2026-09-13 追问"接续还是并行?
    # 别按下葫芦起了瓢" → 改为接续)。这里只做每日体检打点 (dry_run — 只查不拉)。
    try:
        from vibedollar_v2.pipeline import sub_pull as _sp
        _rc = _sp.refresh_stale_comments(dry_run=True)
        print(f"[v3-scheduler] daily: 评论锚点体检 锚点 {_rc.get('anchors')} "
              f"陈旧 {_rc.get('stale')} (tick 内每 {_sp.REFRESH_COMMENTS_EVERY_TICKS} "
              f"轮刷 {_sp.REFRESH_COMMENTS_PER_STEP} 个)")
    except Exception as _rce:  # noqa: BLE001 — 体检失败不影响 daily
        print(f"[v3-scheduler] daily: 评论锚点体检跳过 ({str(_rce)[:60]})")
    # -3.4d. run_log 日清 (2026-09-13 owner 定调 ①): 保留 RUN_LOG_KEEP_DAYS 天。
    try:
        _n = prune_run_log()
        print(f"[v3-scheduler] daily: run_log 清理 {_n} 行 "
              f"(保留 {RUN_LOG_KEEP_DAYS} 天)")
    except Exception as _rle:  # noqa: BLE001 — 日志清理失败不影响 daily
        print(f"[v3-scheduler] daily: run_log 清理跳过 ({str(_rle)[:60]})")
    # -3.4e. L2 线索保鲜 (触达助手 P1, 2026-09-14): "**已评分 relevant 且未触达**"的
    # 线索每日现查一次 (帖是否已删/已锁/已归档) —— 1 请求 / 100 条, 上限 200 条 = 2 请求。
    # 为什么不放 tick: 同 -3.4c (单线程调度) — 这里量小、幂等、且是"每日"语义。
    try:
        from vibedollar_v2.pipeline import sub_safety as _ss
        _lr = _ss.refresh_leads(limit=200, scored_only=True)
        print(f"[v3-scheduler] daily: L2 线索保鲜 取 {_lr.get('leads')} 条 → "
              f"实查 {_lr.get('checked')} (已删 {_lr.get('removed')}, "
              f"锁定 {_lr.get('locked')}) 请求数 {_lr.get('requests')}")
    except Exception as _lre:  # noqa: BLE001 — 保鲜失败不影响 daily
        print(f"[v3-scheduler] daily: L2 保鲜跳过 ({str(_lre)[:60]})")
    # -3.4f. 触达监控 —— **2026-09-23 移出 daily**: 改由主循环的 6h 块负责
    #   (见 `if now - last_monitor >= MONITOR_INTERVAL`)。原来挂在这里导致实际是
    #   "每天一次", 与文档写的"每 6 小时按用户名发现"不符 (owner 2026-09-23 确认要改)。
    #   存活复查 (T+24h/72h/7d) 也随那次调用一起做, 不必在 daily 里重跑。
    # -3.5. FTS 每日重建 (2026-08-20 Review E2: 覆盖崩溃窗口 FTS 缺行)
    try:
        from vibedollar_v2.pipeline import post_store
        n = post_store.rebuild_fts_daily()
        print(f"[v3-scheduler] daily: FTS 重建 {n} 帖")
    except Exception as e:  # noqa: BLE001
        pass
    # -3.6. source_health 保留策略 (2026-09-15; 2026-09-17 owner 确认 30 → 7 天) ——
    #   零消费者的纯写入遥测表 (唯一读者 health_report 已于 09-09 废弃), 保留窗口只影响
    #   dump 体积, 不影响任何服务 (实测 30 天 99 万行/98MB → 7 天约 23 万行/23MB)。
    #   内部已分批删 (不在日更里做大 DELETE)。
    try:
        from vibedollar_v2.pipeline import monitoring as _mon
        _n_sh = _mon.purge_source_health()
        if _n_sh:
            print(f"[v3-scheduler] daily: source_health 清理 {_n_sh} 行 "
                  f"(保留 {_mon.SOURCE_HEALTH_KEEP_DAYS} 天)")
    except Exception as _she:  # noqa: BLE001 — 清理失败不影响 daily
        print(f"[v3-scheduler] daily: source_health 清理跳过 ({str(_she)[:60]})")
    # -2. 回灌消费 (用户评分 irrelevant → kw 降权; sent 过期清理)
    fb = {}
    try:
        fb = word_optimizer.consume_feedback()
        if (fb.get("penalized") or fb.get("expired") or fb.get("cleaned_terminal")):
            print(f"[v3-scheduler] daily: 回灌 {fb['penalized']} kw 降权, "
                  f"{fb['expired']} sent 过期, "
                  f"{fb.get('cleaned_terminal', 0)} 终态清理 "
                  f"(expired/closed 保留 90 天)")
    except Exception as e:  # noqa: BLE001
        fb = {"err": str(e)[:80]}
    # -2.2. F2 病词自动退役 — v2.1 (2026-09-08 裁决⑥) 停用自动执行:
    # 退役决定收归 agent。consume_feedback 仍聚合 irrelevant → avg_score
    # (降权分信号), 但服务端不再据它自动退役 — agent 读 avg_score 后自行
    # vibe_keyword_remove。函数保留可手动调 (retire_sick_words)。
    # try:
    #     sick = word_optimizer.retire_sick_words()
    #     if sick.get("retired"):
    #         print(f"[v3-scheduler] daily: F2 退役 {sick['retired']} 病词 "
    #               f"({[d['kw'] for d in sick.get('detail', [])][:6]})")
    # except Exception as e:  # noqa: BLE001
    #     pass
    # -2.5. 词池维护 (2026-08-21 Review R6: failed 词永不恢复 → 每日恢复)
    # 2026-09-09 (C-2): 随词搜腿退役停用 — word_queue 无消费者排期,
    # failed→pending 恢复/sync_ref_counts 每日维护失去意义。函数保留
    # (word_pool.sync_ref_counts 仍被手动 retire_zero_hit 一致性复用)。
    # try:
    #     from vibedollar_v2.pipeline import word_pool
    #     r = word_pool.sync_ref_counts()          # 幂等防漂移 + failed→pending 重置
    #     n_retry = 0
    #     with word_pool._conn() as cq:
    #         n_retry = cq.execute(
    #             "UPDATE word_queue SET status='pending', attempts=0, last_error='' "
    #             "WHERE status='failed' AND ref_count > 0").rowcount
    #         cq.commit()
    #     if r.get("updated") or n_retry:
    #         print(f"[v3-scheduler] daily: 词池 sync={r.get('updated',0)} "
    #               f"failed 恢复 {n_retry}")
    # except Exception as e:  # noqa: BLE001
    #     pass
    # -1.5. 抽检 — 2026-09-05 (P3 后端去 LLM) 已停用:
    # audit_sample 用服务端 llm_scorer.batch_score 抽检用户评分 (防作弊护栏)
    # — 评分已全归消费方 (用户/agent 自己的 key) — 服务端无样本可审 —
    # 历史上 sampled=0 (空转)。护栏语义随评分前端化消失。
    # -1. 回滚检查 (兜底阶梯第 2 层: 新词表现差 → 旧词回归)
    # 2026-09-09 (职责边界收口 — docs/backend-role-boundary-audit-fix-20260909.md):
    # rollback_pending 停用自动执行。它与 F2/F3/decide_* 同类 — 自动恢复旧词/
    # 换词 = 词表生命周期决策, 收归 agent (vibe_keyword_remove/add 显式驱动)。
    # 生产取证: kw_backup pending 1916 行, 14 天内 924 次自动回滚 (含复活
    # 场景句噪声词/删除 agent 维护词), 不写 optimize_events 审计。函数保留
    # 可手动调 (word_optimizer.rollback_pending) 或改作"可回滚候选"数据返回。
    # roll = {}
    # try:
    #     roll = word_optimizer.rollback_pending()
    #     if roll.get("rolled_back"):
    #         print(f"[v3-scheduler] daily: 回滚 {roll['rolled_back']} 个新词")
    # except Exception as e:  # noqa: BLE001
    #     roll = {"err": str(e)[:80]}
    # -0.9. decide_* 每日迁移 — v2.1 (2026-09-08 裁决⑥) 停用:
    # decide_kw 的 retire 分支把 avg_score 降权分误当 hit 率 (RETIRE_SCORE=1.0
    # 语义未随 A'' 迁移) → 0 命中/轻降权词被误 retire 且无留档无审计
    # (docs/decide-kw-avg-semantics-bug-20260908.md); 且按裁决退役决定收归
    # agent。monitor 迁移同停 (状态迁移也是服务端替 agent 决策) — 现有
    # monitor 词保留供词搜排序, 不再自动新增。函数保留可手动调。
    # try:
    #     from vibedollar_v2.pipeline import feedback as _fb
    #     _dk = _fb.decide_kw()
    #     _ds = _fb.decide_sub()
    #     _nm = len(_dk.get("monitor") or [])
    #     _nr = len(_dk.get("retire") or [])
    #     _sm = len(_ds.get("monitor") or [])
    #     _sr = len(_ds.get("retire") or [])
    #     if _nm or _nr or _sm or _sr:
    #         print(f"[v3-scheduler] daily: decide 词 M{_nm}/R{_nr} "
    #               f"sub M{_sm}/R{_sr}")
    # except Exception as _fe:  # noqa: BLE001 — decide 失败不影响 daily
    #     print(f"[v3-scheduler] daily: decide 跳过 ({str(_fe)[:60]})")
    # 0. 专属词表 LLM 优化 — 2026-09-05 (P3 后端去 LLM) 已停用:
    # optimize_daily (服务端扩词 — 缺口最大用户) 与 sub 换血 optimize_sub_pool
    # (服务端 LLM 生成 sub) 均不再调度 — 扩词由消费方 (前端编排器/skill agent/
    # 营销无头 agent) 读 vibe_sub_health 承诺缺口驱动; sub 池靠 reserve_sync
    # (lead_pool 命中数据链) + 词搜真实帖 ensure_sub 自维持。
    word = {"triggered": False, "reason": "P3 disabled (consumer-driven)"}
    # roll 恒空 (rollback_pending 停用 — 见上文) — 保留键供 scheduler_loop 消费
    roll: dict = {"rolled_back": 0, "detail": []}
    # 2. 承诺检查报告 (纯查询零 LLM — 保留 — 内部监控用)
    commit = []
    try:
        from vibedollar_v2.pipeline.optimizer import check_all_users_commitment
        commit = check_all_users_commitment()
    except Exception as e:  # noqa: BLE001
        commit = [{"err": str(e)[:80]}]
    return {"word": word, "blood": [], "commitment": commit, "roll": roll,
            # 2026-09-17: 清理删除量进 run_log → 巡检能看**趋势**
            # (首轮 244 万是一次性的; 之后单日仍 >50 万 / 连续 3 日 >10 万 = 口径又错位)
            "cleanup": {"post": int(n_post or 0), "comment": int(n_comm or 0)}}


# [废弃 2026-09-09 C-2] _kw_anchor_subs / WORDS_LIB_MODE / run_word_searches —
# 词搜腿退役 (调度已停, 见 scheduler_loop)。internal 库内再捞空转 (new=0);
# 池外定向 = **加清单 → 服务端排队取货** (vibe_sub_list_update → sub_pull_request);
# 词表全语料匹配由 product_match 管线承担。2026-09-11: 原 vibe_search_probe
# (同步拉取探针) 已从工具面下线 — 拉取面统一在 sub_pull。

# def _kw_anchor_subs(kw: str, c, prov=None, limit: int = 3) -> list[str]:
#     """词 → 锚点 sub (2026-08-22 改造: 词搜改 ArcticShift 锚点式)。
#
#     ① 词关联订阅 (product_keywords → product_subs) → 订阅历史命中 sub
#        (lead_pool.subreddit)
#     ② 无历史 → 词核心词前缀搜 sub (search_subreddits_by_prefix, 相关性锚点)
#     ③ 最终 fallback → 全局活跃 sub 池 (interval 升序, 高频优先)
#     """
#     from vibedollar_v2.pipeline.kw_utils import kw_core
#     sub_ids = [r[0] for r in c.execute(
#         "SELECT DISTINCT ps.id FROM product_keywords pk JOIN product_subs ps "
#         "ON ps.product_id = pk.product_id WHERE pk.kw=? AND pk.status='active'",
#         (kw,))]
#     subs: list[str] = []
#     for sid in sub_ids:
#         subs += [r[0] for r in c.execute(
#             "SELECT DISTINCT subreddit FROM lead_pool "
#             "WHERE sub_id=? AND subreddit!='' LIMIT ?", (sid, limit))]
#     subs = list(dict.fromkeys(s for s in subs if s))
#     if not subs and prov is not None:
#         core = kw_core(kw)
#         if core:
#             try:
#                 subs = prov.search_subreddits_by_prefix(core, limit=limit) or []
#             except Exception:  # noqa: BLE001 — 前缀搜失败降级全局池
#                 subs = []
#     if not subs:
#         subs = [r[0] for r in c.execute(
#             "SELECT sub FROM sub_pull_state "
#             "WHERE sub!='' ORDER BY current_interval ASC, last_pull_at ASC LIMIT ?",
#             (limit,))]
#     return subs[:limit]


# R35 (V2 复兴阶段 1-c): 词搜库内化开关 — 2026-09-09 C-2 词搜腿退役后无消费者
# WORDS_LIB_MODE = os.environ.get("WORDS_LIB_MODE", "internal")


# def run_word_searches() -> dict:
#     """词池排期搜索 (2026-08-22 改造: AnySearch 全局搜 → ArcticShift 锚点式)。
#
#     背景: AnySearch CLI 返回网页而非 Reddit 帖 (解析空转, 全系统词搜断)。
#     ArcticShift 无全局搜索 → 词搜改 sub 锚点 + sub 内关键词搜索
#     (search_by_query), 与用户架构理解一致 (sub 为锚点 + 关键词)。
#
#     pending + ref_count>0 + 当日未搜 → 每词取锚点 sub
#     → ArcticShift search_by_query(sub, kw) sub 内搜词 → post_store 入库
#     → 新命中 sub ensure_sub 入池 (保留 §4.5) + 评论层 (C1 锚点搜评论, 保留)
#     → mark_searched / mark_failed
#     """
#     from vibedollar_v2.pipeline import word_pool, post_store, sub_pull
#     from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
#         ArcticShiftProvider)
#     today = time.strftime("%Y-%m-%d")
#     c = word_pool._conn()
#     try:
#         kws = [r[0] for r in c.execute(
#             "SELECT kw FROM word_queue WHERE ref_count>0 AND status='pending' "
#             "AND (last_searched_date='' OR last_searched_date != ?) "
#             "LIMIT ?", (today, WORD_SEARCH_BUDGET)).fetchall()]
#     finally:
#         c.close()
#     if not kws:
#         return {"searched": 0, "detail": []}
#     prov = ArcticShiftProvider()
#     from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
#     detail, n_new_total, n_new_sub = [], 0, 0
#     _t0 = time.time()
#     for kw in kws:
#         # D (2026-08-25 调度死锁修复): 词搜总超时 5min 硬限 — 防任何
#         # 慢因 (网络/重试) 卡单线程调度 (pull_sub/pipeline 排队)
#         if time.time() - _t0 > 300:
#             print(f"[words] 总超时 5min — 提前结束 ({len(detail)} 词完成)")
#             break
#         # B (2026-08-25): ArcticShift 429 限流中 → break 整轮 (不 mark_failed —
#         # 词保持 pending 下轮再试; 避免 40 次无效请求 + 不污染 failed 状态)
#         if _asp._RATE_LIMITED and time.time() - _asp._RATE_LIMITED < 300:
#             print(f"[words] ArcticShift 429 限流中 — 本轮中止 ({len(detail)} 词完成)")
#             break
#         try:
#             # 词 → 锚点 sub → sub 内关键词搜 (库内 tsv 或 ArcticShift)
#             c2 = word_pool._conn()
#             try:
#                 anchor_subs = _kw_anchor_subs(kw, c2, prov=prov)
#             finally:
#                 c2.close()
#             posts: list[dict] = []
#             fetched_subs: list[str] = []
#             # 2026-08-22: 长短语 sub 内搜返回 0 → 用核心短语 (2-3 词)
#             from vibedollar_v2.pipeline.kw_utils import kw_query
#             query = kw_query(kw)
#             for sub in anchor_subs:
#                 if WORDS_LIB_MODE == "internal":
#                     # R35: 库内匹配 (post_store tsv @@ — sub_pull 已
#                     # 持续入库 — 零外部 API)
#                     got = post_store.fts_match(query, sub=sub, limit=5)
#                     for p in got:
#                         p["subreddit"] = p.get("sub", sub)
#                 else:
#                     rc = prov.search_by_query(sub, query, limit=5, days=30)
#                     got = rc if isinstance(rc, list) else (rc.get("data") or [])
#                     for p in got:
#                         if isinstance(p, dict):
#                             p.setdefault("subreddit", sub)
#                 if got:
#                     posts.extend(got)
#                     fetched_subs.append(sub)
#             n = post_store.upsert_posts(posts)
#             word_pool.mark_searched(kw)
#             # 2026-09-07 F3 (M3): 词搜执行 = 该词外部供给通道已轮过 —
#             # 回写关联 product_keywords.last_observed (一词多产品共用词池
#             # 全标记; qc 语义不动 — qc 只由 pipeline record_kw 维护)
#             try:
#                 _wq = word_pool._conn()
#                 try:
#                     _wq.execute(
#                         "UPDATE product_keywords SET last_observed=? WHERE kw=? "
#                         "AND status IN ('active','monitor')",
#                         (time.strftime("%Y-%m-%d %H:%M:%S"), kw))
#                     _wq.commit()
#                 finally:
#                     _wq.close()
#             except Exception:  # noqa: BLE001 — 回写失败不影响词搜
#                 pass
#             # §4.5: 结果帖 subreddit → sub 入池 (幂等)
#             new_subs: list[str] = []
#             for p in posts:
#                 sub = (p.get("subreddit") or "").lstrip("r/")
#                 if not sub:
#                     continue
#                 r = sub_pull.ensure_sub(sub)
#                 if r.get("created"):
#                     new_subs.append(sub)
#             detail.append({"kw": kw[:30], "anchor_subs": fetched_subs,
#                            "fetched": len(posts), "new": n,
#                            "new_subs": new_subs})
#             n_new_total += n
#             n_new_sub += len(new_subs)
#             # 2026-09-03 (评论线索恢复): 原 C1 评论腿 (词搜锚点 Arctic
#             # comments/search?body=) 已移除 — 端点死 (422/超时实证) — 评论
#             # 采集改 comment_enrich (需求帖评论富集 — 独立 30min 段)
#         except Exception as e:  # noqa: BLE001
#             word_pool.mark_failed(kw)
#             detail.append({"kw": kw[:30], "err": str(e)[:60]})
#     return {"searched": len(kws), "new_total": n_new_total,
#             "new_subs": n_new_sub, "detail": detail}


def _load_last_monitor() -> float:
    """触达发现的持久化断点 (2026-09-23): 与 _load_last_daily 同款 —— 从 run_log 读
    上次 event='monitor' 的时间, 重启不顺延。无历史 → now (首次部署不立刻刷)。"""
    try:
        from vibedollar_v2.pipeline import sub_pull
        c = sub_pull._conn()
        try:
            r = c.execute(
                "SELECT ts FROM run_log WHERE event='monitor' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if r and r[0]:
                return time.mktime(time.strptime(r[0], "%Y-%m-%d %H:%M:%S"))
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        pass
    return time.time()


def _load_last_daily() -> float:
    """R34 (2026-08-26): daily 断点持久化 — 从 run_log 读上次 daily 时间
    (权威 — 重启不重置 → 部署不再顺延 24h → 超 24h 立即补跑)。
    无历史 (首次部署) → now (R13 防启动即卡语义保留)。"""
    try:
        from vibedollar_v2.pipeline import sub_pull
        c = sub_pull._conn()
        try:
            r = c.execute(
                "SELECT ts FROM run_log WHERE event='daily' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if r and r[0]:
                return time.mktime(time.strptime(r[0], "%Y-%m-%d %H:%M:%S"))
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 读失败退化为启动时刻
        pass
    return time.time()


# [废弃 2026-09-12] _run_zero_hit_retire — 两个调用点 (下方 tick 内) 早已注释
#   (v2.1 2026-09-08 裁决⑥); 其依赖的 word_optimizer.retire_zero_hit 已随
#   kw_backup 表清理而停用 (owner 2026-09-12「都清理」) → 保留只在被误调时抛
#   AttributeError。需时从 git 历史恢复 (并先恢复 kw_backup 表 + 退役调度决策)。
# def _run_zero_hit_retire() -> None:
#     """F3 (2026-09-07): 零命中词退役触发 — pipeline/fresh_kw 后调用。
#     首轮 FTS 0 命中即退 (qc>=1 由 M1 观测落库)。纯 SQL, 幂等。"""
#     try:
#         from vibedollar_v2.pipeline import word_optimizer as _wo
#         zr = _wo.retire_zero_hit()
#         if zr.get("retired"):
#             print(f"[v3-scheduler] zero_hit 退役 {zr['retired']} 词: "
#                   f"{[d['kw'][:24] for d in zr.get('detail', [])][:8]}")
#     except Exception as _ze:  # noqa: BLE001 — 退役失败不影响主循环
#         print(f"[v3-scheduler] zero_hit 退役跳过 ({str(_ze)[:60]})")


def _bulk_pull_worker() -> None:
    """v2.2 池外 sub 取货 worker (daemon 线程, 2026-09-09): 串行处理
    sub_pull_request 队列 — 每 sub 帖+评滚动拉 (≤2min) + 入池。
    独立线程 (不可并入 60s tick — 双通道单 sub ≤2min 会卡死拉取循环);
    与 tick 共享 ArcticShift 全局锁 (provider._ARCTIC_LOCK) 天然串行防风暴。
    空队列 sleep 30s; 任务间 sleep 5s 喘息。
    """
    import threading
    time.sleep(10)  # 启动延迟 (让主循环先就绪)
    while True:
        try:
            from vibedollar_v2.pipeline import sub_pull
            r = sub_pull.run_bulk_pull_once()
            if r.get("ran"):
                s = r.get("sub", "")
                n_p = r.get("n_posts", 0)
                n_c = r.get("n_comments", 0)
                if r.get("err"):
                    print(f"[bulk-pull] r/{s} failed: {r['err'][:80]}")
                else:
                    print(f"[bulk-pull] r/{s} 取货完成: 帖+{n_p} 评+{n_c} → 已入池")
                time.sleep(5)
            else:
                time.sleep(30)  # 空队列
        except Exception as e:  # noqa: BLE001 — worker 自愈
            print(f"[bulk-pull] worker 异常: {str(e)[:100]}")
            time.sleep(30)


def scheduler_loop():
    """常驻调度: 60s 拉取 + 30min 管线/守卫/发现 + 每日。全闭环明细打点。
    (2026-09-09 C-2: 词搜腿退役 — 见下方注释段)"""
    import threading
    from vibedollar_v2.pipeline import run_log
    cfg = _cfg()
    print("[v3-scheduler] 启动 (pull 60s / pipeline 30min+自适应 / reserve 8h / daily 24h)")
    # v2.2 (2026-09-09): 池外取货 worker 线程 (sub_pull_request 队列)
    threading.Thread(target=_bulk_pull_worker, daemon=True).start()

    # 2026-09-24 (owner 报 "调度主心跳停摆 19min"): **存活心跳与工作量解耦**。
    #   原来只有 pull 一条心跳, 而 pull 腿被上游拖慢时 (实测 archive ReadTimeout 风暴能让
    #   一轮 pull 花 15-25 分钟 —— 见 run_log 的 pull 间隔 15/20/22/25min), 巡检就喊
    #   "v3-backend 宕/卡死", 其实进程一直好好活着 (systemd NRestarts=0, 主循环在 sleep)。
    #   现在独立守护线程每 60s 写一条 tick:
    #     · tick 停 = 进程真宕/卡死 (🔴) · tick 正常但 pull 慢 = **上游慢** (🟡, 别再喊宕机)
    def _heartbeat_tick():
        while True:
            try:
                run_log.log("tick", True, "alive")
            except Exception:  # noqa: BLE001 — 心跳写失败绝不能影响主循环
                pass
            time.sleep(60)

    threading.Thread(target=_heartbeat_tick, daemon=True, name="heartbeat").start()

    # 2026-10-19: 全量评论轮转独立线程 —— 与主循环解耦 (理由见 1.8 那段)。
    #   provider 层的 _ARCTIC_LOCK 仍是串行的, 所以本线程与帖腿只是**请求级**交替,
    #   不会把整个主循环卡住。每一步都自带异常兜底, 失败不影响其余腿。
    def _comment_sweep_worker():
        while True:
            try:
                from vibedollar_v2.pipeline import sub_pull as _sp3
                if _sp3.COMMENT_SWEEP_ENABLED:
                    _cs = _sp3.comment_sweep_tick(COMMENT_SWEEP_PER_RUN)
                    if _cs.get("skipped"):
                        run_log.log("comment_sweep", True,
                                    f"skipped={_cs['skipped']} seeded={_cs.get('seeded', 0)}")
                    else:
                        run_log.log("comment_sweep", True,
                                    f"picked={_cs.get('picked', 0)} "
                                    f"swept={_cs.get('swept', 0)} new={_cs.get('new', 0)} "
                                    f"errs={_cs.get('errs', 0)} seeded={_cs.get('seeded', 0)} "
                                    f"rl={_cs.get('rl_hit', 0)} t={_cs.get('t')}s")
            except Exception as _cse:  # noqa: BLE001 — 轮转失败绝不影响主循环
                try:
                    run_log.log("comment_sweep", False, "worker", str(_cse)[:200])
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(COMMENT_SWEEP_INTERVAL)

    threading.Thread(target=_comment_sweep_worker, daemon=True,
                     name="comment-sweep").start()
    last_pipeline = 0
    last_reserve = 0  # 2026-09-03: 双轨储备名单巡检 8h
    # R34: 持久化断点 (读上次 daily) — 原 time.time() 重启即顺延 24h →
    # 频繁部署 daily 长期空窗 (08-25 16:29 后 31h+ 实证)
    last_daily = _load_last_daily()
    last_monitor = _load_last_monitor()   # 触达发现 6h (2026-09-23 owner)
    # 2026-09-07: 新词表插队 (每 60s) + pipeline 间隔动态 (负载自适应)
    last_fresh_kw = 0
    last_fresh_post = 0     # 2026-09-24: 新帖即时匹配 (新鲜层) 的上次检测时刻
    last_release = 0.0   # 未判定超时释放 (2026-09-19 §b1)
    last_heat = 0.0             # 帖子热度刷新 (2026-10-18 方案 B)
    pipe_interval = PIPELINE_INTERVAL_BASE
    while True:
        # 1. sub 拉取 (60s) — 汇总 + 每 sub 明细
        try:
            from vibedollar_v2.pipeline import sub_pull
            r = sub_pull.tick_once()
            pulled = r.get("pulled", [])
            # C3 (2026-09-11): 观测打点 —— 分层/批量/限流状态入 run_log
            # (原只记 pulled/paused/retired, 看不出"退避中"与"hot/warm 分配")
            if r.get("skipped") == "rate_backoff":
                run_log.log("pull", True,
                            f"rate_backoff streak={r.get('rl_streak', 0)} "
                            f"next_in={r.get('next_tick_in', 0)}s")
            else:
                run_log.log("pull", True, f"pulled={len(pulled)} "
                            f"paused={len(r.get('paused', []))} "
                            f"retired={len(r.get('retired', []))} "
                            f"prioritized={r.get('prioritized', 0)} "
                            f"hot/warm/tail={r.get('tier_hot')}/{r.get('tier_warm')}/"
                            f"{r.get('tier_tail')} batch={r.get('batch')} "
                            f"rl={int(bool(r.get('rate_limited')))}"
                            + (" ⚠️RL_WARN" if r.get("rl_warn") else ""))
            for p in pulled:
                run_log.log("pull_sub", True, product=p.get("sub", ""),
                            detail=f"new={p.get('new', 0)} fetched={p.get('fetched', 0)} "
                                   f"interval={p.get('interval', 0)}")
            for s in r.get("paused", []):
                run_log.log("pull_sub", False, product=s,
                            detail="paused", err="signal")
            for s in r.get("retired", []):
                run_log.log("pull_sub", False, product=s,
                            detail="retired", err="7d observe")
            # ① 评论锚点刷新 (tick 内接续步) 的打点 — 每 20 轮 1 个 sub
            _cr = r.get("comment_refresh") or {}
            if _cr.get("refreshed"):
                run_log.log("comment_refresh", True,
                            " ".join(f"{s}(+{_cr.get('n_comments', 0)})"
                                     for s in _cr["refreshed"])
                            + f" stale={_cr.get('stale')} errs={_cr.get('errs', 0)}")
            elif _cr.get("err"):
                run_log.log("comment_refresh", False, "tick_step", _cr["err"])
        except Exception as e:  # noqa: BLE001
            run_log.log("pull", False, "tick_once", str(e)[:200])
        now = time.time()
        # 1.5. 新词表插队 (2026-09-07): 每 60s 检测 — 词表比 last_run 新
        # 的订阅立即匹配 (不等 30min 轮 — 新建/重建/扩词即时出候选)
        if now - last_fresh_kw >= FRESH_KW_INTERVAL:
            try:
                fr = run_fresh_kw_subs(cfg)
                if fr.get("ran"):
                    run_log.log("fresh_kw", True,
                                f"ran={fr['ran']} " +
                                " ".join(f"s{d['sub_id']}:pooled={d.get('pooled', 0)}"
                                         for d in fr.get("detail", [])))
                    print(f"[v3-scheduler] 新词表即时匹配 {fr['ran']} 订阅")
                    # F3 零命中退役 — v2.1 (裁决⑥) 停用自动执行, 收归 agent
                    # _run_zero_hit_retire()
            except Exception as e:  # noqa: BLE001
                run_log.log("fresh_kw", False, "run_fresh_kw_subs", str(e)[:200])
            last_fresh_kw = now
        # 1.6. 新帖即时匹配 (2026-09-24, 新鲜层): 订阅的 sub 里刚发的帖 → 立刻匹配入池,
        #     不等 ~22 分钟的常规轮 (owner: "互动最关键的是帖子发出后 10 分钟内")。
        if now - last_fresh_post >= FRESH_POST_INTERVAL:
            try:
                fp = run_fresh_post_subs(cfg)
                if fp.get("ran"):
                    run_log.log("fresh_post", True,
                                f"ran={fp['ran']} " +
                                " ".join(f"s{d['sub_id']}:pooled={d.get('pooled', 0)}"
                                         for d in fp.get("detail", [])))
                    print(f"[v3-scheduler] 新帖即时匹配 {fp['ran']} 订阅")
            except Exception as e:  # noqa: BLE001
                run_log.log("fresh_post", False, "run_fresh_post_subs", str(e)[:200])
            last_fresh_post = now
        # 1.7. 未判定超时释放 (2026-09-19 §b1) — 每 10min 全库兜底
        # 为什么需要调度兜底: vibe_leads 的懒释放只在"有人领取"时跑 —— 一个
        # 订阅若长时间没人调领取, 它的 pending 就会一直挂着 (徽标/口径不一致)。
        # 这条把 24h 未判定的 sent 统一回池 (保留 first_claimed_at → 不重复计费;
        # web 人工待判由 lead_release 内部谓词排除, 永不释放)。
        # 单批 500 行 + 独立事务: 不长时间锁表。
        if now - last_release >= RELEASE_INTERVAL:
            try:
                from vibedollar_v2.pipeline import lead_release as _lrel
                _rc = _lrel.release_stale_standalone(reason="scheduler@10min")
                if _rc["released"]:
                    print(f"[v3-scheduler] 未判定超时释放 {_rc['released']} 条 "
                          f"(cutoff={_rc['cutoff']}, target={_rc['target']})")
            except Exception as _lre:  # noqa: BLE001 — 释放失败不影响主循环
                run_log.log("unjudged_release", False, "scheduler", str(_lre)[:200])
            last_release = now
        # 1.7 帖子热度刷新 (30min, 2026-10-18 方案 B)
        #   帖赞数原本是**首次入库快照** (INSERT OR IGNORE, 之后永不更新) →
        #   新帖 2 赞涨到 500 赞库里仍是 2, 热帖榜/线索热度系统性偏低。
        #   2026-10-18 晚改口径: **按榜上名次挑** (活跃 sub x 90 天, 每个 sub 只看前 100 名,
        #   按名次横扫) —— 旧口径按时间挑, 实测全打在帖龄 0-2 小时的帖上, 与用户看的榜头
        #   几乎不重叠。帖龄 <=14 天最多刷 4 次, 更老的只刷 1 次 (幼年快照读一次就修好了)。
        #   单轮 100 条 (见 pipeline/heat_refresh.py)。撞过 429 → 自己跳过, 不跟取货腿抢请求。
        if now - last_heat >= HEAT_REFRESH_INTERVAL:
            try:
                from vibedollar_v2.pipeline import heat_refresh as _hr
                _hs = _hr.tick_once()
                if _hs.get("skipped"):
                    run_log.log("heat_refresh", True, f"skipped={_hs['skipped']}")
                elif _hs.get("error"):
                    run_log.log("heat_refresh", False, "tick_once", _hs["error"])
                else:
                    run_log.log("heat_refresh", True,
                                f"cand={_hs.get('candidates', 0)} "
                                f"fetched={_hs.get('fetched', 0)} "
                                f"missing={_hs.get('missing', 0)} "
                                f"ok={_hs.get('ok', 0)} "
                                f"removed={_hs.get('removed', 0)} "
                                f"scope={_hs.get('scope_subs', 0)} t={_hs.get('t')}s")
            except Exception as _hre:  # noqa: BLE001 — 刷新失败不影响主循环
                run_log.log("heat_refresh", False, "tick_once", str(_hre)[:200])
            last_heat = now
        # 1.8 全量评论轮转 —— **已挪到独立守护线程** (见 _comment_sweep_worker)。
        #   原因 (2026-10-19 实测): 同步跑在主循环里时, 一轮 25 个 sub 要 50~139s,
        #   把主循环从 31 轮/小时 (≈116s) 拖到 18 轮/小时 (≈200s) —— 帖腿的拉取节奏
        #   被连带打慢 42%。轮转是"语料面保鲜", 不该和"订阅面新鲜度"抢同一个循环。
        # 2. 词搜 (30min) — 2026-09-09 (C-2) 退役:
        # 词搜腿 (run_word_searches — word_queue 取词 → 锚点 sub 内搜 → 入库)
        # 已停用。internal 模式 (库内再捞) 实测 new=0 空转 (语料全量已入库);
        # external 池外定向 = 加清单 → 服务端排队取货 (vibe_sub_list_update);
        # 2026-09-11: 原 vibe_search_probe (同步拉取探针) 已下线。
        # 词表词的全语料匹配由 product_match 30min 管线 (run_pipelines) 承担 —
        # agent 语料判据用 pipeline_recent / vibe_supply_status, 不再依赖词搜腿。
        # word_queue 表保留 (agent 加词仍联动 ref_count), 但不再排期搜索;
        # 每日维护 (sync_ref_counts/failed→pending) 同步停用 (见 run_daily)。
        # 函数保留可手动调 (run_word_searches — docs/backend-role-boundary-
        # audit-fix-20260909.md §5.4 C-2)。
        # if now - last_words >= WORD_SEARCH_INTERVAL:
        #     try:
        #         r = run_word_searches()
        #         run_log.log("words", True,
        #                     f"searched={r['searched']} new={r.get('new_total', 0)} "
        #                     f"new_subs={r.get('new_subs', 0)}")
        #         for d in r.get("detail", []):
        #             run_log.log("word_kw", True, product=d.get("kw", ""),
        #                         detail=f"fetched={d.get('fetched', 0)} new={d.get('new', 0)} "
        #                                f"new_subs={d.get('new_subs', [])}")
        #     except Exception as e:  # noqa: BLE001
        #         run_log.log("words", False, "run_word_searches", str(e)[:200])
        #     last_words = now
        # 3. 管线 (30min 自适应) — 汇总 + 每订阅明细 (候选/打分/入池)
        if now - last_pipeline >= pipe_interval:
            # 3a. B3 订阅驱动补拉: 2026-09-09 (v2.2 S2) 退役自动拉, 2026-09-21 连模块
            # 一起删除 —— 选 sub 只能是 agent 从目录里搜 (vibe_sub_catalog /
            # vibe_sub_search) 或客户手动指定; 池外 sub 由清单触发批量取货队列。
            try:
                r = run_pipelines(cfg)
                run_log.log("pipeline", True, f"subs={r['subs']} pooled={r['pooled']} "
                                               f"skipped={r.get('skipped', 0)}")
                for d in r.get("detail", []):
                    # 2026-09-18 (P1): 闸门命中时带上 blocked=<gate> —— 原先
                    # "无词表"与"无 sub 清单"两行 detail 逐字相同 (都是
                    # kws=0 matched=0 ...), 运维无从区分真因 (e2e §4.2 实证)。
                    _blk = (f" blocked={d['block_reason']}"
                            if d.get("block_reason") else "")
                    run_log.log("pipeline_sub", d.get("ok", True),
                                product=f"sub{d.get('sub_id', '')}",
                                detail=f"kws={d.get('kws', 0)} matched={d.get('matched', 0)} "
                                       f"scored={d.get('scored', 0)} pooled={d.get('pooled', 0)}"
                                       + _blk,
                                err=str(d.get("err", ""))[:200])
            except Exception as e:  # noqa: BLE001
                run_log.log("pipeline", False, "run_pipelines", str(e)[:200])
            # 守卫 (30min) — 汇总 + 每账号明细 (触发/结果/缺口原因)
            try:
                from vibedollar_v2.pipeline import commitment_guard
                g = commitment_guard.guard(cfg)
                run_log.log("guard", True,
                            f"checked={g.get('checked', 0)} triggered={g.get('triggered', 0)}")
                for d in g.get("detail", []):
                    run_log.log("guard_account", True,
                                product=str(d.get("api_key", ""))[:12],
                                detail=f"line={d.get('line')} today={d.get('today')} "
                                       f"ok={d.get('ok')} triggered={d.get('triggered')} "
                                       f"reason={d.get('reason', '')}")
            except Exception as e:  # noqa: BLE001
                run_log.log("guard", False, "commitment_guard", str(e)[:200])
            # 3c. comment_enrich (按帖拉评论) — 2026-09-09 (v2.2) 退役:
            # 评论改 sub 级双通道取货 (清单 sub 整 sub 拉评), 按帖富集路径
            # 停用 (成本低收益小, 且双通道已覆盖)。函数保留可手动调。
            # try:
            #     from vibedollar_v2.pipeline import comment_enrich
            #     ce = comment_enrich.run_batch(limit=COMMENT_BATCH)
            #     run_log.log("comment", True, ...)
            # except Exception as _ce2: ...
            # F3 零命中退役 — v2.1 (2026-09-08 裁决⑥) 停用自动执行:
            # 退役决定收归 agent (服务端只把 hit=0/无产出词作为数据随
            # vibe_keywords 返回, agent 读后自行 vibe_keyword_remove)。
            # 函数保留可手动调 (word_optimizer.retire_zero_hit)。
            # _run_zero_hit_retire()
            last_pipeline = now
            # 3d. 负载自适应 (2026-09-07): 轮后读 loadavg — 忙则延长下轮
            # 间隔 (×2 封顶 2h), 闲则恢复 30min。2 核 VPS: 30min 轮 ~32s
            # 占 11%, 余量大; loadavg > 2.5 (125%) 说明系统忙 (可能其他
            # 任务/拉帖高峰) — 匹配轮让路; < 1.0 恢复。插队单跑不受门控。
            _la = _loadavg_1min()
            if _la > LOAD_HIGH and pipe_interval < PIPELINE_INTERVAL_MAX:
                pipe_interval = min(pipe_interval * 2, PIPELINE_INTERVAL_MAX)
                print(f"[v3-scheduler] 负载 {_la:.2f} > {LOAD_HIGH} — "
                      f"pipeline 间隔延长至 {pipe_interval // 60}min")
            elif _la < LOAD_LOW and pipe_interval > PIPELINE_INTERVAL_BASE:
                pipe_interval = PIPELINE_INTERVAL_BASE
                print(f"[v3-scheduler] 负载 {_la:.2f} < {LOAD_LOW} — "
                      f"pipeline 恢复 {PIPELINE_INTERVAL_BASE // 60}min")
        # 3e. 触达发现 (6h) — 2026-09-23 (owner: "要"): 原本只在 daily 段跑 → 实际每天一次,
        #   与文档"每 6 小时按用户名发现"不符。单独排期; 发现游标只由发现腿推进 (§3.15)。
        if now - last_monitor >= MONITOR_INTERVAL:
            try:
                from vibedollar_v2.pipeline import outreach_monitor as _om
                _dr = _om.monitor_step()
                _disc = _dr.get("discovered") or []
                _wrote = sum(int((x or {}).get("wrote") or 0) for x in _disc)
                _fetched = sum(int((x or {}).get("fetched") or 0) for x in _disc)
                _cl = _dr.get("claims") or {}
                print(f"[v3-scheduler] monitor: 发现 {_dr.get('users')} 个用户 "
                      f"(取回 {_fetched} 条评论 → 登记 {_wrote} 条); "
                      f"认领重查 {_cl.get('claims', 0)} 条 → 补登记 {_cl.get('resolved', 0)}")
                # 2026-09-23 (owner): 参考池的**复采腿** —— 赞数会涨而快照会旧, 每轮复采
                #   一小批"评论快照过期"的交付帖 (默认 40 帖/轮 ≈ 160/天), 让高互动存量追上现实。
                _rp = {}
                try:
                    from vibedollar_v2.pipeline import reply_pool as _rpool
                    _rp = _rpool.refresh(limit=40)
                    print(f"[v3-scheduler] monitor: 参考池复采 {_rp.get('posts')} 帖 → "
                          f"新入库 {_rp.get('new')} 条")
                except Exception as _rpe:  # noqa: BLE001 — 复采失败不影响监控
                    print(f"[v3-scheduler] monitor: 参考池复采跳过 ({str(_rpe)[:60]})")
                # 2026-09-23 (owner: "养号的帖子发出去会监控效果吗? 和触达那样"): 养号评论的
                #   效果复查 —— 存活 / 赞数(≈karma) / 有人回, 每 6 小时一轮, 最近 7 天。
                _wu = {}
                try:
                    from vibedollar_v2.pipeline import warmup as _wum
                    _wu = _wum.recheck_logged()
                    print(f"[v3-scheduler] monitor: 养号复查 {_wu.get('checked', 0)} 条 "
                          f"(存活 {_wu.get('alive', 0)} / 被删 {_wu.get('removed', 0)} / "
                          f"赞 {_wu.get('score_sum', 0)})")
                except Exception as _wue:  # noqa: BLE001 — 养号复查失败不影响监控
                    print(f"[v3-scheduler] monitor: 养号复查跳过 ({str(_wue)[:60]})")
                run_log.log("monitor", True,
                            f"users={_dr.get('users')} fetched={_fetched} wrote={_wrote} "
                            f"claims={_cl.get('claims', 0)} resolved={_cl.get('resolved', 0)} "
                            f"pool_posts={_rp.get('posts', 0)} pool_new={_rp.get('new', 0)} "
                            f"pool_by_sub={_rp.get('by_sub') or {}} "
                            f"wu_checked={_wu.get('checked', 0)} wu_alive={_wu.get('alive', 0)} "
                            f"wu_removed={_wu.get('removed', 0)} wu_score={_wu.get('score_sum', 0)}")
            except Exception as _me:  # noqa: BLE001 — 发现失败不影响主循环
                run_log.log("monitor", False, "scheduler", str(_me)[:200])
                print(f"[v3-scheduler] monitor 跳过 ({str(_me)[:60]})")
            last_monitor = now
        # 4. 每日 (24h) — 回滚/换血/优化/承诺 明细
        if now - last_daily >= DAILY_INTERVAL:
            try:
                r = run_daily(cfg)
                _cl = r.get("cleanup") or {}
                run_log.log("daily", True,
                            f"blood={len(r['blood'])} commitment={len(r['commitment'])} "
                            f"cleanup_post={int(_cl.get('post', 0))} "
                            f"cleanup_comment={int(_cl.get('comment', 0))}")
                for b in r.get("blood", []):
                    run_log.log("blood_sub", b.get("ok", True),
                                product=f"sub{b.get('sub_id', '')}",
                                detail=f"new={b.get('new_sub', b.get('n_new_sub', 0))} "
                                       f"replaced={b.get('n_replaced_sub', b.get('replaced', 0))}",
                                err=str(b.get("err", ""))[:200])
                rb = r.get("roll", {})
                for x in rb.get("detail", []):
                    run_log.log("rollback_kw", True, product=x.get("product", ""),
                                detail=f"old={x.get('old')} new={x.get('new')}")
                w = r.get("word", {})
                # 修复1 (2026-08-20): 冷却/观测不足等"跳过"不是失败 → ok=True
                # 2026-09-05 P3: "P3 disabled" = 后端去 LLM 后扩词归消费方 → 正常
                skip_reasons = {"cooldown", "no observation", "no product",
                                "llm empty", "daily cap reached",
                                "P3 disabled (consumer-driven)"}
                w_ok = w.get("ok", False) or w.get("reason") in skip_reasons
                run_log.log("optimize_product", w_ok,
                            product=w.get("product", ""),
                            detail=f"n_new={w.get('n_new', 0)} "
                                   f"replaced={w.get('n_replaced', 0)} "
                                   f"added={w.get('n_added', 0)} "
                                   f"reason={w.get('reason', '')}",
                            err=str(w.get("err", ""))[:200])
                for cm in r.get("commitment", []):
                    run_log.log("commit_account", True,
                                product=str(cm.get("api_key", ""))[:12],
                                detail=f"projected={cm.get('projected')} quota={cm.get('quota')} "
                                       f"can_fulfill={cm.get('can_fulfill')} active={cm.get('is_active')}")
            except Exception as e:  # noqa: BLE001
                run_log.log("daily", False, "run_daily", str(e)[:200])
            last_daily = now
        # 5. 双轨储备名单巡检 (8h — 2026-09-03 用户定稿: 动态清单 —
        # 命中≥3 产品+入池≥40 → 90 天深; 其余被命中 + 热度 top-500 → 7 天浅;
        # 升降级自动。职责 = 后端语料供给管理 (ArcticShift 替代 — 容量约束
        # 下决定拉哪些 sub/拉多深/内容留多久 — docs/backend-role-boundary-
        # audit-fix-20260909.md §1.2); 热度腿是容量/产出管理, 与相关性无关,
        # 相关性判断归 agent)
        if now - last_reserve >= RESERVE_INTERVAL:
            try:
                from vibedollar_v2.pipeline.post_store import reserve_sync
                rs = reserve_sync()
                run_log.log("reserve", True,
                            f"deep={rs.get('deep_n', 0)} "
                            f"shallow={rs.get('shallow_n', 0)} "
                            f"upgraded={len(rs.get('upgraded', []))} "
                            f"downgraded={len(rs.get('downgraded', []))}")
            except Exception as e:  # noqa: BLE001
                run_log.log("reserve", False, "reserve_sync", str(e)[:200])
            # C4 (2026-09-12): 稳态分层频率 —— 全池按业务价值重设新鲜度上限
            # (hot 1h / warm 6h / tail 24h, 超预算则 warm/tail 等比例拉长;
            #  tick 每轮只处理到期的 40-60 个, 这里一次让全池生效) + 预算观测
            try:
                from vibedollar_v2.pipeline import sub_pull
                ti = sub_pull.apply_tier_intervals()
                rep = sub_pull.pull_budget_report()
                run_log.log("pull_tiers", True,
                            f"subs={ti.get('subs')} changed={ti.get('changed')} "
                            f"hot/warm/tail={ti.get('hot')}/{ti.get('warm')}/{ti.get('tail')} "
                            f"rate={ti.get('rate_projected')}/{ti.get('budget')}req/h "
                            f"due={rep.get('due_now')} eta={rep.get('eta_min')}min"
                            + (" ⚠️OVER_BUDGET" if ti.get("over_budget") else ""))
            except Exception as e:  # noqa: BLE001
                run_log.log("pull_tiers", False, "apply_tier_intervals", str(e)[:200])
            last_reserve = now
        # 保留清理 (每天一次)
        try:
            run_log.cleanup()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(60)


if __name__ == "__main__":
    import json
    if "--once" in sys.argv:
        cfg = _cfg()
        r = {}
        from vibedollar_v2.pipeline import sub_pull
        r["pull"] = sub_pull.tick_once()
        print(json.dumps(r, ensure_ascii=False, indent=1)[:2000])
    elif "--pipeline" in sys.argv:
        print(json.dumps(run_pipelines(_cfg()), ensure_ascii=False, indent=1)[:2000])
    elif "--fresh-kw" in sys.argv:
        # 2026-09-07: 新词表订阅即时匹配 (手动触发验证)
        print(json.dumps(run_fresh_kw_subs(_cfg()), ensure_ascii=False, indent=1)[:2000])
    # 2026-09-09 (C-2): --words 词搜 CLI 随腿退役 (run_word_searches 已注释)
    # elif "--words" in sys.argv:
    #     print(json.dumps(run_word_searches(), ensure_ascii=False, indent=1)[:2000])
    elif "--daily" in sys.argv:
        print(json.dumps(run_daily(_cfg()), ensure_ascii=False, indent=1)[:2000])
    elif "--reserve" in sys.argv:
        from vibedollar_v2.pipeline.post_store import reserve_sync
        print(json.dumps(reserve_sync(), ensure_ascii=False, indent=1)[:2000])
    elif "--comments" in sys.argv:
        # 评论线索恢复: 手动富集一轮 (需求帖评论 → comment_store)
        from vibedollar_v2.pipeline.comment_enrich import run_batch
        _clim = 10
        if "--limit" in sys.argv:
            _clim = int(sys.argv[sys.argv.index("--limit") + 1])
        print(json.dumps(run_batch(limit=_clim), ensure_ascii=False, indent=1))
    elif "--daemon" in sys.argv:
        scheduler_loop()
    else:
        print("用法: --once / --pipeline / --fresh-kw / --daily / --reserve / "
              "--comments / --daemon")
