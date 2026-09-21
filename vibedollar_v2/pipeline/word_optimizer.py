#!/usr/bin/env python3
"""V3 word_optimizer 专属词表 LLM 优化闭环 (M3.5, 2026-08-19 V3 方案 §4.3)。

闭环: 承诺不兑现 + 活跃 → LLM 基于专属词表+表现表生成新词 → 替换低效词
  → product_keywords (active/removed) → 下次产品侧匹配生效

2026-09-09 (P3 服务端去 LLM): 上面这条闭环的**调度已停** —— `optimize_daily` /
  `optimize_sub_pool` / `retire_sick_words` / `retire_zero_hit` / `rollback_pending`
  的调用点全部注释 (裁决⑥ + backend-role-boundary-audit-fix-20260909.md A1a);
  现役只剩 `consume_feedback` (评分反馈消费 + 降权)。词优化决策归 agent/app。
2026-09-12 (owner 定调「都清理」): word_queue 引用联动已移除 (表已 DROP);
  行业词链 (industry_keywords 等) 同步清理; kw_backup + optimize_log 建表已去掉
  (两表停写且回滚调度已停 → 已 DROP)。见 docs/pg-schema-producers-consumers-
  20260912.md §4.7 与 docs/kw-change-log-and-opt-domain-cleanup-20260912.md。
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

OPTIMIZE_N = 5          # 每次替换词数 (2026-08-22 用户定调: 3→5 加快探索)
OPTIMIZE_PER_PRODUCT = 6  # 每 product 每日优化次数 (2026-08-23 用户定调: 非账号非全局)
GLOBAL_OPT_ABNORMAL_CAP = 1000  # 仅防单账号 bug 死循环 (不随规模限制正常使用)
PRODUCT_COOLDOWN = 3600   # 产品冷却 24h→1h (2026-08-20 用户定稿放开: 每日交付保底优先)


def _conn():
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _record_opt_event(c, api_key, tier, product, product_id, outcome, reason, n_new=0, n_new_sub=0, n_replaced=0):
    """优化事件完整历史 (2026-08-23 用户定调: 成功/失败/跳过全记, 供分析)。"""
    try:
        c.execute(
            "INSERT INTO optimize_events (ts, date, api_key, tier, product, product_id, "
            "outcome, reason, n_new_kw, n_new_sub, n_replaced) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), time.strftime("%Y-%m-%d"), api_key, tier,
             product, product_id, outcome, reason[:120], n_new, n_new_sub, n_replaced))
    except Exception:  # noqa: BLE001
        pass  # 事件日志失败不影响主流程


def _ensure_opt_tables(c) -> None:
    """优化事件台账建表 (幂等)。

    2026-09-12 (owner 定调「都清理」): 去掉 kw_backup + optimize_log 建表 ——
    两表均已停写 (kw_backup 最后 2026-09-08 10:07 / optimize_log 2026-09-05 12:13)
    且已 DROP。**这里的 CREATE 是本文件现役函数 `consume_feedback` 每日调用的**,
    即上一轮只 DROP 不删代码会导致两表每天复活 —— 故先删建表再删表。
    保留 optimize_events (现役: mcp_server.vibe_opt_log 写入) + feedback_trust
    (consume_feedback LEFT JOIN 用)。
    """
    c.execute("""CREATE TABLE IF NOT EXISTS optimize_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, date TEXT, api_key TEXT DEFAULT '', tier TEXT DEFAULT '',
        product TEXT DEFAULT '', product_id INTEGER DEFAULT 0,
        outcome TEXT DEFAULT 'optimized',   -- optimized / failed / skipped
        reason TEXT DEFAULT '',             -- 成功: "+N词/-M词"; 失败: 原因
        n_new_kw INTEGER DEFAULT 0, n_new_sub INTEGER DEFAULT 0,
        n_replaced INTEGER DEFAULT 0)""")
    # 抽检护栏 (2026-08-20): 用户反馈可信度
    c.execute("""CREATE TABLE IF NOT EXISTS feedback_trust (
        api_key TEXT PRIMARY KEY,
        trust_rate REAL DEFAULT 1.0,
        checked_at TEXT DEFAULT '')""")


# [废弃 2026-09-09] _weak_kws — 原 取产品专属词表低效词 (降权分最低 N 个) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _weak_kws(c, product_id: int, limit: int = OPTIMIZE_N) -> list[str]:
#     """该产品专属词表低效词: 降权分最低 (A'' — avg_score 专供降权, 无表现=0 也弱)。"""
#     rows = c.execute(
#         "SELECT kw FROM product_keywords pk "
#         "WHERE pk.product_id=? AND pk.status='active' "
#         "ORDER BY COALESCE(pk.avg_score, 0) ASC LIMIT ?",
#         (product_id, limit)).fetchall()
#     return [r[0] for r in rows]


# [废弃 2026-09-09] _has_observation — 原 检查产品观测门槛 (专属词+跑过管线+词观测≥3) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _has_observation(c, product: str, product_id: int) -> bool:
#     """观测门槛: 产品有专属词 + 跑过管线 (product_subs.last_run_at) + 词观测≥3。"""
#     sub = c.execute(
#         "SELECT 1 FROM product_subs WHERE product=? AND status='active' "
#         "AND last_run_at != '' LIMIT 1", (product,)).fetchone()
#     if not sub:
#         return False
#     n_kw = c.execute(
#         "SELECT COUNT(*) FROM product_keywords WHERE product_id=? AND status='active'",
#         (product_id,)).fetchone()[0]
#     if n_kw == 0:
#         return False
#     try:
#         row = c.execute("SELECT MAX(query_count) FROM product_keywords").fetchone()
#         return bool(row and row[0] and row[0] >= 3)
#     except sqlite3.OperationalError:
#         return False


# [废弃 2026-09-09] optimize_product — 原 V3 单产品专属词表 LLM 优化闭环 (生成/替换/引用联动/备份) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def optimize_product(product_id: int, product: str, api_key: str,
#                      tier: str, cfg=None) -> dict:
#     """专属词表优化闭环 (1 个产品): LLM 生成新词 → V3 替换 → 备份 → 日志。"""
#     from vibedollar_v2.pipeline import word_pool
#     from vibedollar_v2.pipeline.optimizer import llm_optimize_kw_subs

    # cfg 传 DEEPSEEK 环境 (llm_optimize_kw_subs 内部用 os.getenv)
#     if cfg is not None and cfg.deepseek_key:
#         os.environ["DEEPSEEK_API_KEY"] = cfg.deepseek_key

#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
#         if not _has_observation(c, product, product_id):
#             _record_opt_event(c, api_key, tier, product, product_id, "failed", "no observation")
#             return {"ok": False, "reason": "no observation", "product": product[:30]}
        # 产品 24h 冷却 (review 修复: product 归一化 strip+lower, 防大小写漏冷却)
#         last = c.execute(
#             "SELECT ts FROM optimize_log WHERE LOWER(TRIM(product))=LOWER(TRIM(?)) "
#             "ORDER BY id DESC LIMIT 1", (product,)).fetchone()
#         if last and last[0]:
#             try:
#                 lt = time.mktime(time.strptime(last[0], "%Y-%m-%d %H:%M:%S"))
#                 if time.time() - lt < PRODUCT_COOLDOWN:
#                     _record_opt_event(c, api_key, tier, product, product_id, "failed", "cooldown")
#                     return {"ok": False, "reason": "cooldown", "product": product[:30]}
#             except ValueError:
#                 pass
#     finally:
#         c.close()

    # LLM 生成新词 (复用 v2, 失败返回 {})
    # F2 修复: 传 product_id → 优化上下文仅该产品词表
    # 方案 C (2026-08-23): 最近 2 轮 optimized 均 0 命中 → 场景模式
#     _direction = "normal"
#     try:
#         _c2 = _conn()
#         _hits = [r[0] for r in _c2.execute(
#             "SELECT reason FROM optimize_events WHERE product=? AND outcome='optimized' "
#             "AND reason LIKE 'hit0%' ORDER BY id DESC LIMIT 2", (product,)).fetchall()]
#         _c2.close()
#         if len(_hits) >= 2:
#             _direction = "scene"
#     except Exception:
#         pass
#     optimized = llm_optimize_kw_subs(product, product_id=product_id, direction=_direction) or {}
#     new_kws = [k.strip().lower() for k in optimized.get("new_keywords", [])
#                if k and k.strip()]
#     if not new_kws:
#         _record_opt_event(c, api_key, tier, product, product_id, "failed", "llm empty")
#         return {"ok": False, "reason": "llm empty", "product": product[:30]}

    # 2026-08-23 方案 B (调查报告): 新词 FTS 验证 — 拆核心词试匹配 post_store,
    # 0 命中丢弃 (滤掉 SEO 长尾词), 30% 兜底防冷门缩空; 仅优化替换路径 (初始化豁免)
#     try:
#         from vibedollar_v2.pipeline import post_store
#         from vibedollar_v2.pipeline.kw_utils import kw_query

#         def _kw_hits(k):
#             try:
#                 return len(post_store.fts_match(kw_query(k), limit=1))
#             except Exception:
#                 return 0
#         kept = [k for k in new_kws if _kw_hits(k) > 0]
        # 🔴 2026-08-23 复评修复: dropped 必须在 new_kws 赋值前算 (原恒 0 → 方案 C 信号失效)
#         dropped = len(new_kws) - len(kept)
#         if not kept and new_kws:
            # 兜底: 全部 0 命中 → 保留 30% (防词表缩空)
#             kept = new_kws[:max(1, int(len(new_kws) * 0.3))]
#         new_kws = kept
        # 记录 0 命中丢弃数 (供方案 C 方向切换信号)
#         if dropped:
#             _record_opt_event(c, api_key, tier, product, product_id, "optimized",
#                               f"hit0 dropped={dropped}", len(kept), 0, 0)
#     except Exception:
#         pass  # 验证失败 → 全量使用 (保守)
#     if not new_kws:
#         _record_opt_event(c, api_key, tier, product, product_id, "failed", "0-hit filtered")
#         return {"ok": False, "reason": "0-hit filtered", "product": product[:30]}

    # V3 替换: 1:1 配对 (低效词 → 新词), 引用联动
#     c = _conn()
#     n_replaced = 0
#     now = time.strftime("%Y-%m-%d %H:%M:%S")
#     try:
#         _ensure_opt_tables(c)
#         weak = _weak_kws(c, product_id, limit=len(new_kws))
#         pairs: list[tuple[str, str]] = []
#         for i, new_kw in enumerate(new_kws[:len(weak)]):
#             old_kw = weak[i]
#             if not old_kw or old_kw == new_kw:
#                 continue
            # 备份旧词 (A'': 查 product_keywords — avg_score 降权分 / hit_count 累计候选)
#             row = c.execute(
#                 "SELECT avg_score, COALESCE(hit_count,0), COALESCE(n_pooled,0) "
#                 "FROM product_keywords WHERE product_id=? AND kw=?",
#                 (product_id, old_kw)).fetchone()
#             if row:
#                 avg, nc, np_ = row
#                 hr = round(np_ / nc, 3) if nc else 0
#             else:
#                 avg, hr = 0, 0
#             c.execute(
#                 "INSERT INTO kw_backup (kw, avg_score, n_candidates, n_pooled, hit_rate, "
#                 "replaced_by, product, replaced_at, status) VALUES (?,?,?,?,?,?,?,?,?)",
#                 (old_kw, avg, row[1] if row else 0, row[2] if row else 0,
#                  hr, new_kw, product, now, "pending"))
#             pairs.append((old_kw, new_kw))
        # 日志 (对齐 v2 列)
#         c.execute(
#             "INSERT INTO optimize_log (date, api_key, tier, product, "
#             "n_new_kw, n_new_sub, n_replaced, ts) VALUES (?,?,?,?,?,?,?,?)",
#             (time.strftime("%Y-%m-%d"), api_key, tier, product,
#              len(new_kws), 0, len(pairs), now))
#         _record_opt_event(c, api_key, tier, product, product_id, "optimized",
#                           f"+{len(new_kws)}词/-{len(pairs)}", len(new_kws), 0, len(pairs))
#         c.commit()
#     finally:
#         c.close()
    # V3 引用联动 (事务外, word_pool 独立连接 — 防 database is locked)
#     n_replaced = 0
#     for old_kw, new_kw in pairs:
#         r1 = word_pool.remove_kw(product_id, old_kw)
#         word_pool.add_kw(product_id, new_kw)
#         if r1.get("ok"):
#             n_replaced += 1
    # 扩词追加 (2026-08-19 日线守卫发现: 纯替换不扩词 — 1:1 配对外的新词丢弃,
    # 词表不长 → 日线缺口持续) → 剩余新词全部追加进专属词表
#     n_added = 0
#     paired_new = {p[1] for p in pairs}
#     for new_kw in new_kws:
#         if new_kw in paired_new:
#             continue
#         if word_pool.add_kw(product_id, new_kw).get("ok"):
#             n_added += 1
#     return {"ok": True, "product": product[:30], "n_new": len(new_kws),
#             "n_replaced": n_replaced, "n_added": n_added,
#             "new_kws": [p[1] for p in pairs]}


# ── 回滚检查 (2026-08-20 补线: V3 kw_backup 无消费方) ──
# [废弃 2026-09-12] rollback_pending — 原 V3 词替换回滚 (kw_backup.status='pending'
#   → 新词观察满 → 命中差 → 旧词回 product_keywords)。两重废弃:
#   ① 自动调度早停 (2026-09-09 裁决⑥ / backend-role-boundary-audit-fix-20260909.md
#      A1a, v3_scheduler 调用点已注释);
#   ② owner 2026-09-12「都清理」把 kw_backup 表 DROP (停写 + 1916 行 pending
#      永远不会被处理) → 依赖表已不存在, 保留可调用代码 = 留雷。
#   需时从 git 历史恢复 (并先恢复 kw_backup 表 + 回滚调度决策)。
ROLLBACK_OBS = 3          # 新词观察窗口: query_count >= 3 后评估 (对齐 v2)
ROLLBACK_HIT_RATIO = 0.5  # 新词 hit_rate < 旧词 hit_rate × 0.5 → 回滚
ROLLBACK_MIN_ABS = 1.0    # 绝对下界: 新词 avg_score < 1 才回滚 (防旧词 avg 极低永不回滚)

# def rollback_pending() -> dict:
#     """V3 回滚: kw_backup pending → 新词观察满 → 命中差 → 旧词回专属词表。
#
#     兜底阶梯第 2 层: 扩词不劣化。每日调度调用。
#     """
#     from vibedollar_v2.pipeline import word_pool
#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
#         rows = c.execute(
#             "SELECT id, kw, hit_rate, replaced_by, product FROM kw_backup "
#             "WHERE status='pending'").fetchall()
#     finally:
#         c.close()
#     rolled = []
#     for bid, old_kw, old_hr, new_kw, product in rows:
#         c = _conn()
#         try:
#             # A'': 新词表现查 product_keywords (先取 pid — 与回滚共用)
#             pid = c.execute(
#                 "SELECT product_id FROM products WHERE LOWER(TRIM(name))=LOWER(TRIM(?))",
#                 (product,)).fetchone()
#             if not pid:
#                 continue
#             nq = c.execute(
#                 "SELECT query_count, COALESCE(avg_score,0), COALESCE(hit_count,0), "
#                 "COALESCE(n_pooled,0), kw_type FROM product_keywords "
#                 "WHERE product_id=? AND kw=?", (pid[0], new_kw)).fetchone()
#             if not nq or nq[0] < ROLLBACK_OBS:
#                 continue  # 观察不足, 再等
#             # A (2026-09-04 scorer-context 后续): entity 词豁免回滚 —
#             # 两步召回定稿: entity = 召回层 (客户域实体词), 生命周期归
#             # decide_kw monitor/retire; FTS 命中天然低于旧 tail 词搜时代,
#             # 回滚按命中判"差"会误删正在产线索的词 (sub345 00:34 换词
#             # 02:25 被回滚实锤: nail art pooled3/builder gel pooled1 被删)。
#             if nq[4] == "entity":
#                 c.execute("UPDATE kw_backup SET status='kept' WHERE id=?", (bid,))
#                 c.commit()
#                 continue
#             new_hr = (nq[3] / nq[2]) if nq[2] else 0
#             # B (2026-09-04): avg_score = 降权分 (0=无负反馈=中性) — 原
#             # "新词 avg<1 = 绝对差" 恒真 (新词无降权恒 0) → 观察满即回滚。
#             # 改: 仅当旧词确实有产出 (old_hr>0) 且新词明显更差才回滚 —
#             # 旧词无产出时保留新词 (回滚无意义)。
#             worse = old_hr > 0 and new_hr < old_hr * ROLLBACK_HIT_RATIO
#             if not worse:
#                 c.execute("UPDATE kw_backup SET status='kept' WHERE id=?", (bid,))
#                 c.commit()
#                 continue
#             # 回滚: 旧词回专属表 (pid 已取), 新词移除
#             # 2026-08-20 Review B2 修复: LOWER(TRIM) 归一 (与冷却查询一致,
#             # 否则大小写/空格差异 → 查不到 → 该词永不回滚)
#             word_pool.add_kw(pid[0], old_kw)
#             word_pool.remove_kw(pid[0], new_kw)
#             c.execute("UPDATE kw_backup SET status='rolled_back' WHERE id=?", (bid,))
#             c.commit()
#             rolled.append({"old": old_kw, "new": new_kw, "product": product[:30]})
#         finally:
#             c.close()
#     return {"rolled_back": len(rolled), "detail": rolled}


# ── 回灌消费 (2026-08-20 用户评审: scoring_feedback 只有写入无消费方) ──
FEEDBACK_PENALTY = -3.0   # 每条 irrelevant → avg_score -3 (进 _weak_kws 更快)
SENT_EXPIRE_DAYS = 7      # sent 超 7 天未评 → expired (防循环白嫖: 不再重发同一用户)
# C5 (2026-09-11 lead_pool 治理): rejected 保留 30 → **90 天** —— `vibe_rejected` /
# `vibe_recover_lead` 的复审窗口需要更长 (正文明细随行保留)。
REJECTED_RETENTION_DAYS = 90
# C5: 未领候选 (new) 超 **30 天**未领 → 清理 (未领即过期; 与"池已清理则不交付"同口径:
# 30 天前的候选其正文多半已随 post_store 90 天/comment_store 清理滚掉)
NEW_RETENTION_DAYS = 30
# C5: 单订阅未领候选上限 (**5,000**) — 超出按 score DESC, created_at DESC 保留头部
SUB_CAND_CAP = 5000
# C5: 单次调度每个 sub 最多删多少行 (一次性历史积压由 scripts/cleanup_lead_pool.py
# 分批处理; 这里只做稳态兜底, 防某天一次删几十万行把表锁死/撑爆 WAL)
CAND_CAP_PER_RUN = 5000
# C5: 单次调度最多清理多少条超龄 new (同上 — 稳态每天几百条, 历史积压走脚本)
STALE_NEW_PER_RUN = 20000
# 2026-09-13 (owner 定调): **终态清理** —— `expired` / `closed` 原先**没有任何清理
# 规则** (只覆盖 new/sent/rejected) → 会永久累积 (实测 expired 357 行 / closed 105 行;
# 且"池中无正文不交付"路径会持续产生 closed)。与 rejected 对齐保留 90 天。
TERMINAL_RETENTION_DAYS = 90
TERMINAL_CLEAN_PER_RUN = 5000   # 每轮上限 (防一次删太多 — 同其它治理规则纪律)


def feedback_has_evidence(user_verdict, user_score, user_reason) -> bool:
    """一条评分反馈**是否带证据** —— 零证据的 irrelevant 不参与降权 (2026-09-22 P0)。

    事故背景 (实测): 素材采集器的适配器把"这一批没判出来"写成了
    `irrelevant + score 0 + 空理由` —— 18,143 条这样的假反馈把 8 个产品的
    35~56 个源词 avg_score 一路压到 -30 (F2 退役线 -6 的 5 倍), 而 agent 读的就是
    avg_score 排序/去留。回灌链只该消费**证据**, 不该消费"没判出来"。

    口径纯**结构性** (不看内容语义 — 服务端零语义):
      · 非 irrelevant → 返回 False (本函数只服务降权路径);
      · irrelevant 且 (score > 0 或 reason 非空) → 有证据
        (人端 app 发 1/60, agent 端必带 reason — 两条真实路径都满足);
      · irrelevant + score 0 + 空理由 → **零证据**。
    """
    if str(user_verdict or "").strip().lower() != "irrelevant":
        return False
    try:
        sc = int(user_score or 0)
    except (TypeError, ValueError):
        sc = 0
    if sc > 0:
        return True
    return bool(str(user_reason or "").strip())


def consume_feedback() -> dict:
    """消费 scoring_feedback: irrelevant → 聚合成 avg_score 降权分信号; 清理过期 sent。

    v2.1 (2026-09-08 裁决⑥): **只做统计聚合, 不驱动任何自动退役** — avg_score
    是评分反馈的聚合信号 (每条 irrelevant −3, 钳 −30), 随 vibe_keywords 返回给
    agent 读取判断; 退役由 agent 决定 (vibe_keyword_remove)。顺带数据卫生:
    sent 超期 → expired (web 领取的人工待判**不过期**), rejected 超 90 天清理,
    C5: new 超 30 天清理 + 单订阅未领上限 5,000 (超出按 score/新近度裁尾)。
    每日调度调用。返回 {penalized, expired, cleaned_rejected, stale_new, capped, detail}。
    """
    from vibedollar_v2.pipeline import word_pool
    c = _conn()
    try:
        _ensure_opt_tables(c)
        # 未消费的 irrelevant 反馈 (consumed=0), 带用户可信度 (抽检护栏)
        # 2026-08-29 P0 修复: JOIN product_subs 桥接 — scoring_feedback.sub_id
        # (订阅 id) → product_subs.product_id (产品实体 id — product_keywords 维度)
        rows = c.execute(
            "SELECT f.id, f.kw, COALESCE(ps.product_id, 0), "
            "COALESCE(t.trust_rate, 1.0), COALESCE(lp.status, ''), "
            "COALESCE(f.user_score, 0), COALESCE(f.user_reason, '') "
            "FROM scoring_feedback f "
            "LEFT JOIN product_subs ps ON ps.id = f.sub_id "
            "LEFT JOIN feedback_trust t ON t.api_key = f.api_key "
            "LEFT JOIN lead_pool lp ON lp.id = f.lead_id "
            "WHERE f.user_verdict='irrelevant' AND f.kw != '' AND f.consumed=0").fetchall()
        penalized = []
        reverted = 0            # C-4(a): 判定已被人翻转 → 不施加降权的条数
        no_evidence = 0         # 2026-09-22 P0: 零证据反馈 (score 0 + 空理由) 的条数
        for fid, kw, product_id, trust, lp_status, f_score, f_reason in rows:
            # ── 2026-09-22 (P0 事故): **零证据不降权** ──
            # 素材采集器适配器曾把"整批没判出来"写成 irrelevant/score 0/空理由
            # (实测 18,143 条), 把源词 avg_score 压到 -30。只标记 consumed (不重复判),
            # 不施加降权 —— 回灌链只消费证据。
            if not feedback_has_evidence("irrelevant", f_score, f_reason):
                c.execute("UPDATE scoring_feedback SET consumed=1 WHERE id=?", (fid,))
                no_evidence += 1
                continue
            # ── C-4(a) 2026-09-12: **消费时校验最终态** ──
            # 本条反馈是"当时判 irrelevant", 但人工可以在 app 端用 override 把候选翻成
            # relevant (打脸 agent)。若不校验, 那笔 −3 会永久留在 product_keywords.avg_score,
            # 而 F2 会对 `query_count≥3 且 avg_score≤-6` 的 auto 词**自动退役** ——
            # 于是一个"被反复误判又被反复纠正"的词会被静默退役 (越用越坏)。
            # 这里: lead 已不是 rejected → 只标 consumed, **不降权** (留 `reverted` 计数观测)。
            # (owner 2026-09-11 定调: 只做 (a), 不做已消费后的补偿行 (b)。)
            if lp_status and lp_status != "rejected":
                c.execute("UPDATE scoring_feedback SET consumed=1 WHERE id=?", (fid,))
                reverted += 1
                continue
            if not product_id:
                continue  # 无产品实体 id — 跳过 (无法定位 product_keywords 行)
            # A'' (2026-08-29): 降权写 product_keywords (按 sub_id→product_id + kw 隔离)
            # avg_score 专供降权 (决策 A) — 低=差 → get_product_kws 排序后置 / _weak_kws 弱词
            # 护栏: 不可信用户 (一致率<60%) 降权减半 — 防恶意污染
            # 2026-08-29 A'' 修正: 钳位下限 -30 (非 0) — avg_score 是降权分,
            #   钳 0 会与"未降权新词"同分 → 排序失效 (降权对取词零影响)
            penalty = FEEDBACK_PENALTY * (0.5 if trust < TRUST_THRESHOLD else 1.0)
            c.execute(
                # P1-3 (2026-08-25 复评): MAX(a,0) PG 无 — GREATEST SQLite
                # 也无 (从未内建) — CASE WHEN 双兼容 (语义 max(x, -30) 钳下限)
                "UPDATE product_keywords SET avg_score = "
                "CASE WHEN avg_score + ? < -30 THEN -30 ELSE avg_score + ? END, "
                "last_observed=? "
                "WHERE product_id=? AND kw=? AND status='active'",
                (penalty, penalty, time.strftime("%Y-%m-%d %H:%M:%S"),
                 product_id, kw))
            # R35 行业词降权 — v2.1 (2026-09-08 裁决⑥) 停用: 消费方
            # (post_driven_match) 已停用, industry_keywords.hit_count 无读取者;
            # 且按"服务端零决策"原则, 反馈只聚合成 product_keywords.avg_score
            # 信号返回给 agent, 不再旁路修改行业词表。函数保留可手动调。
            # try:
            #     _ik = c.execute(
            #         "SELECT industry_id FROM industry_keywords "
            #         "WHERE kw=? AND status='active'", (kw,)).fetchone()
            #     if _ik:
            #         _nfb = c.execute(
            #             "SELECT COUNT(*) FROM scoring_feedback WHERE kw=?",
            #             (kw,)).fetchone()[0]
            #         if _nfb >= 3:
            #             _drop = 2 if trust >= TRUST_THRESHOLD else 1
            #             c.execute(
            #                 "UPDATE industry_keywords SET hit_count = "
            #                 "CASE WHEN hit_count - ? < 0 THEN 0 "
            #                 "ELSE hit_count - ? END "
            #                 "WHERE industry_id=? AND kw=?",
            #                 (_drop, _drop, _ik[0], kw))
            #             penalized.append(f"{kw}(industry)")
            # except Exception:  # noqa: BLE001 — 行业词降权失败不影响主流程
            #     pass
            c.execute("UPDATE scoring_feedback SET consumed=1 WHERE id=?", (fid,))
            penalized.append(kw)
        # sent 过期 → expired (防循环白嫖: 不回 new 重发)
        # §13 (2026-09-11): **web 端领走的人工待判不过期** (owner 定调「web pending
        # 不过期」— 人什么时候判都算); 只有 agent 领走的 sent 才 7 天过期。
        # 列不存在时 (老库未迁移) 退化为原行为, 不让调度器整体失败。
        _lp_cols = {r[1] for r in c.execute("PRAGMA table_info(lead_pool)").fetchall()}
        _web_gate = (" AND COALESCE(claimed_by, '') != 'web'"
                     if "claimed_by" in _lp_cols else "")
        expire_before = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() - SENT_EXPIRE_DAYS * 86400))
        n_expired = c.execute(
            "UPDATE lead_pool SET status='expired', delivered_at=? "
            "WHERE status='sent' AND sent_at != '' AND sent_at < ?" + _web_gate,
            (time.strftime("%Y-%m-%d %H:%M:%S"), expire_before)).rowcount
        # 2026-08-20 Review P1-1: rejected 清理 (兑现文档 §7 承诺; C5 起保留 90 天)
        clean_before = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() - REJECTED_RETENTION_DAYS * 86400))
        n_clean = c.execute(
            "DELETE FROM lead_pool WHERE status='rejected' AND delivered_at != '' "
            "AND delivered_at < ?", (clean_before,)).rowcount
        # ── C5 (2026-09-11) lead_pool 治理 (每日稳态兜底; 历史积压走
        # scripts/cleanup_lead_pool.py 分批处理) ──
        # ① new 超 30 天未领 → 删 (未领即过期; 陈旧候选的正文多半已随池清理滚掉,
        #    留着只会让领取端拿到"无正文候选"被跳过)
        stale_before = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() - NEW_RETENTION_DAYS * 86400))
        n_stale = c.execute(
            "WITH doomed AS (SELECT id FROM lead_pool WHERE status='new' "
            "AND created_at != '' AND created_at < ? LIMIT ?) "
            "DELETE FROM lead_pool WHERE id IN (SELECT id FROM doomed)",
            (stale_before, STALE_NEW_PER_RUN)).rowcount
        # ② 单订阅未领候选上限 5,000: 超出按 score DESC, created_at DESC 留头部,
        #    每个 sub 每次最多删 CAND_CAP_PER_RUN (稳态; 防一次删几十万行)
        _over = c.execute(
            "SELECT sub_id FROM lead_pool WHERE status='new' "
            "GROUP BY sub_id HAVING COUNT(1) > ?", (SUB_CAND_CAP,)).fetchall()
        n_capped = 0
        for (_sid,) in _over:
            n_capped += c.execute(
                "WITH doomed AS (SELECT id FROM lead_pool WHERE sub_id=? "
                "AND status='new' ORDER BY score DESC, created_at DESC "
                "OFFSET ? LIMIT ?) "
                "DELETE FROM lead_pool WHERE id IN (SELECT id FROM doomed)",
                (int(_sid), SUB_CAND_CAP, CAND_CAP_PER_RUN)).rowcount
        # ③ 终态清理 (2026-09-13 owner 定调): expired / closed 原**无任何出口** →
        #    与 rejected 对齐保留 TERMINAL_RETENTION_DAYS 天, 每轮 ≤ TERMINAL_CLEAN_PER_RUN。
        #    时间基准用 delivered_at (expired 置位时写 = 过期时刻; closed 为无正文不交付
        #    时刻 — 实测 closed 行 delivered_at 全部非空)。
        _term_before = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() - TERMINAL_RETENTION_DAYS * 86400))
        n_terminal = c.execute(
            "WITH doomed AS (SELECT id FROM lead_pool "
            "WHERE status IN ('expired','closed') AND delivered_at != '' "
            "AND delivered_at < ? LIMIT ?) "
            "DELETE FROM lead_pool WHERE id IN (SELECT id FROM doomed)",
            (_term_before, TERMINAL_CLEAN_PER_RUN)).rowcount
        c.commit()
        return {"penalized": len(penalized), "expired": n_expired,
                "cleaned_rejected": n_clean, "stale_new": n_stale,
                "capped": n_capped, "over_cap_subs": len(_over),
                "cleaned_terminal": n_terminal,
                "reverted": reverted,
                "no_evidence": no_evidence,
                "detail": penalized[:20]}
    finally:
        c.close()


# ── F2 病词自动退役 (2026-09-06 管线级误判反馈闭环 ②) ──
# P3 砍掉服务端 optimize_daily/audit 后, "深负词自动退休"通道消失 —
# 词表只增不减 (仅有 decide_kw 的 monitor/retire 迁移管"零产出词",
# 对"误判重灾词 avg_score 深负但仍有 hit"的 auto 词不退役)。
# F2: 每日纯 SQL 状态机 — active auto 词 query_count≥3 且 avg_score≤-6
# (≈≥2 条 irrelevant 反馈的深负) → status='retire' + kw_backup 留档
# (可恢复: add_kw 同词复活) + optimize_events 审计。manual 词豁免。
AUTO_RETIRE_MIN_QUERIES = 3   # 词至少被检索 N 次才可能自动退役 (防新词误杀)
AUTO_RETIRE_AVG = -6.0        # avg_score ≤ -6 (深负 = 持续 irrelevant 降权)


# [废弃 2026-09-12] retire_sick_words — 原 F2 深负退役 (query≥3 & avg≤-6 → retire +
#   kw_backup 留档)。自动调度早停 (2026-09-08 裁决⑥); owner 2026-09-12「都清理」
#   把 kw_backup DROP → 依赖表不存在。需时从 git 历史恢复 (并先恢复 kw_backup 表)。
# def retire_sick_words() -> dict:
#     """F2 深负退役 (v2.1 2026-09-08: 仅手动 — 自动调度已停, 退役收归 agent)。
#
#     纯 SQL 状态机 (零 LLM)。服务端不再自动调用 (v2.1 裁决⑥ — 退役是 agent
#     决定); 此函数保留供宿主/人工按需批量执行, 或作口径参考: 深负 auto 词
#     (query≥3 & avg≤-6) → retire + 留档。
#     返回 {retired, detail:[{kw, product_id, avg}]}。
#     """
#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
#         now = time.strftime("%Y-%m-%d %H:%M:%S")
#         rows = c.execute(
#             "SELECT pk.product_id, pk.kw, pk.query_count, pk.avg_score, "
#             "COALESCE(pk.hit_count, 0), COALESCE(pk.n_pooled, 0), "
#             "COALESCE(ps.product, ''), COALESCE(ps.api_key, ''), "
#             "COALESCE(ak.tier, ''), COALESCE(pk.kw_type, 'entity') "
#             "FROM product_keywords pk "
#             "LEFT JOIN product_subs ps ON ps.product_id = pk.product_id "
#             "AND ps.status = 'active' "
#             # tier 在 api_keys (product_subs 无 tier 列 — PG schema 巡检实证)
#             "LEFT JOIN api_keys ak ON ak.api_key = ps.api_key "
#             "WHERE pk.status = 'active' AND COALESCE(pk.source, 'auto') != 'manual' "
#             "AND pk.query_count >= ? AND pk.avg_score <= ? "
#             "ORDER BY pk.avg_score ASC",
#             (AUTO_RETIRE_MIN_QUERIES, AUTO_RETIRE_AVG)).fetchall()
#         retired = []
#         seen: set = set()
#         for pid, kw, qc, avg, hc, np_, product, api_key, tier, kt in rows:
#             if not pid or (pid, kw) in seen:
#                 continue  # 同 product_id 多活跃订阅 → 防重复留档/记录
#             seen.add((pid, kw))
#             # 留档 (status='archived' — 不进 rollback_pending 的 pending 队列)
#             c.execute(
#                 "INSERT INTO kw_backup (kw, avg_score, n_candidates, n_pooled, "
#                 "hit_rate, replaced_by, product, replaced_at, status) "
#                 "VALUES (?,?,?,?,?,?,?,?,?)",
#                 (kw, avg or 0, hc, np_, round(np_ / hc, 3) if hc else 0,
#                  "auto-retire", product, now, "archived"))
#             c.execute(
#                 "UPDATE product_keywords SET status='retire', removed_at=? "
#                 "WHERE product_id=? AND kw=? AND status='active'",
#                 (now, pid, kw))
#             _record_opt_event(c, api_key, tier, product, pid, "auto_retire",
#                               f"avg={avg} q={qc} type={kt}", 0, 0, 1)
#             retired.append({"kw": kw, "product_id": pid, "avg": avg,
#                             "product": product[:30]})
#         c.commit()
#         return {"retired": len(retired), "detail": retired[:20]}
#     finally:
#         c.close()


# ── F3 零命中退役 (2026-09-07 用户定稿: 快进快出; v2.1 2026-09-08: 仅手动) ──
# 断点2 修复: decide_kw 需 qc>=3 + avg 降权才能 retire — 零命中词 (无反馈
# 无命中) qc 恒 0 永不决策 → 僵尸词占位 (355: 18/23 active q=0; 345: 17/17)。
# F3 语义 (2026-09-07): active auto 词 qc>=1 且 hit=0 且 n_pooled=0 →
# status='retire' + kw_backup 留档。v2.1 (裁决⑥): 服务端不再自动调用 —
# hit=0 作为数据随 vibe_keywords 返回, agent 决定退役/换词/probe。
# 语义保留 (用户裁决): FTS 打 post_store 90 天存量 (~54 万帖) — 首轮 0 命中 =
# 该表达在 90 天语料中不存在 = 确定性结论 (qc>=1 即可) — agent 可据此快决。
ZERO_HIT_MIN_Q = 1  # 帖通道词 (post_store 54 万帖): 首轮 FTS 0 命中即淘汰 (存量语义)
ZERO_HIT_MIN_Q_COMMENT = 5  # 评论通道词 (comment_store 仅 ~1.2 万条, 随 comment_enrich
# 增长): 语料小 0 命中非决定性 — 需多轮观测 (5 轮 ≈ 2.5h pipeline) 才判


# [废弃 2026-09-12] retire_zero_hit — 原 F3 零命中退役 (active auto 词 qc≥1 且
#   hit=0 且 n_pooled=0 → retire + kw_backup 留档)。自动调度早停 (2026-09-08
#   裁决⑥, v3_scheduler 的两个调用点均已注释); owner 2026-09-12「都清理」把
#   kw_backup DROP → 依赖表不存在。需时从 git 历史恢复 (并先恢复 kw_backup 表)。
# def retire_zero_hit() -> dict:
#     """F3 零命中退役 (v2.1 2026-09-08: 仅手动 — 自动调度已停, 退役收归 agent)。
#
#     纯 SQL 状态机 (零 LLM)。服务端不再自动调用 (v2.1 裁决⑥); 保留供宿主/人工
#     按需批量执行, 或作口径参考: active auto 词 qc>=1 且 hit=0 且 n_pooled=0 →
#     retire。manual/monitor/hit>0 豁免 (有产出历史即非零命中)。
#     comment 词阈值放宽 (ZERO_HIT_MIN_Q_COMMENT — 评论语料小)。
#     返回 {retired, detail:[{kw, product_id, qc, kw_type}]}。
#     """
#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
#         now = time.strftime("%Y-%m-%d %H:%M:%S")
#         rows = c.execute(
#             "SELECT pk.product_id, pk.kw, pk.query_count, COALESCE(pk.hit_count,0), "
#             "COALESCE(pk.n_pooled,0), COALESCE(ps.product, ''), "
#             "COALESCE(ps.api_key, ''), COALESCE(ak.tier, ''), "
#             "COALESCE(pk.kw_type, 'entity') "
#             "FROM product_keywords pk "
#             "JOIN product_subs ps ON ps.product_id = pk.product_id "
#             "AND ps.status = 'active' "
#             "LEFT JOIN api_keys ak ON ak.api_key = ps.api_key "
#             "WHERE pk.status = 'active' AND COALESCE(pk.source, 'auto') != 'manual' "
#             "AND COALESCE(pk.hit_count, 0) = 0 AND COALESCE(pk.n_pooled, 0) = 0 "
#             "AND pk.query_count >= CASE WHEN COALESCE(pk.kw_type,'')='comment' "
#             "THEN ? ELSE ? END "
#             "ORDER BY pk.query_count DESC",
#             (ZERO_HIT_MIN_Q_COMMENT, ZERO_HIT_MIN_Q)).fetchall()
#         retired = []
#         seen: set = set()
#         for pid, kw, qc, hc, np_, product, api_key, tier, kt in rows:
#             if not pid or (pid, kw) in seen:
#                 continue  # 同 product_id 多活跃订阅 → 防重复留档/记录
#             seen.add((pid, kw))
#             # 留档 (archived — 不进 rollback_pending pending 队列; add_kw 复活)
#             c.execute(
#                 "INSERT INTO kw_backup (kw, avg_score, n_candidates, n_pooled, "
#                 "hit_rate, replaced_by, product, replaced_at, status) "
#                 "VALUES (?,?,?,?,?,?,?,?,?)",
#                 (kw, 0, hc, np_, 0.0, "zero-hit", product, now, "archived"))
#             c.execute(
#                 "UPDATE product_keywords SET status='retire', removed_at=? "
#                 "WHERE product_id=? AND kw=? AND status='active'",
#                 (now, pid, kw))
#             _record_opt_event(c, api_key, tier, product, pid, "auto_retire",
#                               f"zero_hit q={qc} type={kt}", 0, 0, 1)
#             retired.append({"kw": kw, "product_id": pid, "qc": qc,
#                             "kw_type": kt, "product": product[:30]})
#         # 2026-09-12: 原此处调用 word_pool.sync_ref_counts() 同步 word_queue
#         # 引用计数 —— 该表已删 (owner 定调「都清理」), retire 直改 status 后
#         # "还有谁在用" 由 product_keywords 聚合现算, 无需同步步骤。
#         c.commit()
#         return {"retired": len(retired), "detail": retired[:20]}
#     finally:
#         c.close()


# ── 抽检 15% + 一致率护栏 (2026-08-20 用户评审: 防作弊防线不能空转) ──
SAMPLE_RATE = 0.15        # 用户已评候选抽 15% 做系统复核
TRUST_THRESHOLD = 0.60    # 用户 vs 系统一致率 < 60% → 降权反馈可信度
MIN_SAMPLE_FOR_TRUST = 3  # 最少抽检样本才判定降权 (防新用户 1 条分歧误降权)


# [废弃 2026-09-09] audit_sample — 原 抽检用户评分反馈 15% + 一致率降权护栏 — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def audit_sample(cfg=None) -> dict:
#     """抽检: 对用户已回传的候选 (consumed=1 未抽检) 抽 15% → 系统 LLM 打分
#     → 写 sys_verdict/sys_score → 计算各用户一致率 → <60% 标记不可信 (后续降权反馈)。

#     每日调度调用。打分复用 llm_scorer.batch_score (订阅产品上下文)。
#     """
#     from vibedollar_v2.pipeline import product_match
#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
        # 未抽检的已消费反馈
#         rows = c.execute(
#             "SELECT id, api_key, sub_id, url FROM scoring_feedback "
#             "WHERE consumed=1 AND (sys_verdict='' OR sys_verdict IS NULL) "
#             "ORDER BY id").fetchall()
#     finally:
#         c.close()
#     if not rows:
#         return {"sampled": 0, "detail": []}
#     import random
#     sampled = [r for r in rows if random.random() < SAMPLE_RATE]
#     audited = []
#     for fid, api_key, sub_id, url in sampled:
#         try:
            # 产品上下文 (订阅的产品描述 + sd)
#             info = product_match._sub_info(sub_id)
#             if not info:
#                 continue
#             from pipeline.llm_scorer import batch_score
#             items = [{"id": 0, "text": _lead_text_by_url(url), "comments": []}]
#             scores = batch_score(items, info.get("product_en") or info["product"],
#                                  cfg, timeout=60, supply_demand=info.get("sd_json")) or {}
#             s = scores.get(0) or {}
#             sys_verdict = "relevant" if int(s.get("score") or 0) >= 20 else "irrelevant"
#             c = _conn()
#             try:
#                 c.execute(
#                     "UPDATE scoring_feedback SET sys_verdict=?, sys_score=? WHERE id=?",
#                     (sys_verdict, int(s.get("score") or 0), fid))
#                 c.commit()
#             finally:
#                 c.close()
#             audited.append({"id": fid, "sys_verdict": sys_verdict,
#                             "sys_score": int(s.get("score") or 0)})
#         except Exception:  # noqa: BLE001 — 单条抽检失败不影响
#             continue
    # 一致率: 用户 vs 系统 (api_key 粒度)
#     trusts = {}
#     c = _conn()
#     try:
#         rows2 = c.execute(
#             "SELECT api_key, user_verdict, sys_verdict FROM scoring_feedback "
#             "WHERE sys_verdict != '' AND sys_verdict IS NOT NULL").fetchall()
#         for api_key, uv, sv in rows2:
#             agree = 1 if uv == sv else 0
#             t = trusts.setdefault(api_key, {"n": 0, "agree": 0})
#             t["n"] += 1
#             t["agree"] += agree
#         downgraded = []
#         for api_key, t in trusts.items():
#             rate = t["agree"] / t["n"] if t["n"] else 1.0
            # 2026-08-20 Review: 最少抽检样本才判定 — 新用户 1 条分歧
            # (1/1=0.0) 会误降权 → 对齐 MIN_OBS 哲学 (≥3 条才可信)
#             if t["n"] >= MIN_SAMPLE_FOR_TRUST:
                # R27 (2026-08-26): 恢复机制 — 原仅 rate<0.6 才 UPSERT →
                # 用户一致率回升不更新 → 永久降权 0.5x 无自我修复 →
                # 每次抽检都写 trust_rate (rate 实时) — 用户纠正后自动
                # 恢复 (consume_feedback penalty 0.5x→1x)
#                 c.execute(
#                     "INSERT INTO feedback_trust (api_key, trust_rate, checked_at) "
#                     "VALUES (?,?,?) ON CONFLICT(api_key) DO UPDATE SET trust_rate=?, checked_at=?",
#                     (api_key, round(rate, 2), time.strftime("%Y-%m-%d %H:%M:%S"),
#                      round(rate, 2), time.strftime("%Y-%m-%d %H:%M:%S")))
#                 if rate < TRUST_THRESHOLD:
#                     downgraded.append({"api_key": api_key[:12], "rate": round(rate, 2)})
#         c.commit()
#     finally:
#         c.close()
#     return {"sampled": len(audited), "trust_downgraded": downgraded, "detail": audited[:10]}


# [废弃 2026-09-09] _lead_text_by_url — 原 抽检取候选帖正文 (post_store/lead_pool 兜底) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _lead_text_by_url(url: str) -> str:
#     """从 lead_pool 取候选文本用于抽检打分。"""
#     from vibedollar_v2.pipeline import post_store
#     c = post_store._conn()
#     try:
#         r = c.execute("SELECT title, body FROM post_store WHERE url=?",
#                       (url,)).fetchone()
#     finally:
#         c.close()
#     if r and (r[0] or r[1]):
#         return f"{r[0] or ''}\n{r[1] or ''}"
    # 2026-08-20 Review E1 修复: post_store 90 天清理后回退 lead_pool 字段
    # (title/subreddit/url 兜底, 避免 LLM 只看到裸 url)
#     from vibedollar_v2.pipeline import sub_pull
#     c2 = sub_pull._conn()
#     try:
#         lr = c2.execute(
#             "SELECT title, subreddit FROM lead_pool WHERE url=?",
#             (url,)).fetchone()
#     finally:
#         c2.close()
#     if lr and (lr[0] or lr[1]):
#         return f"{lr[0] or ''}\n[r/{lr[1] or ''}]"
#     return url or ""


# [废弃 2026-09-09] optimize_daily — 原 每日缺口用户产品优化调度入口 — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def optimize_daily(cfg=None) -> dict:
#     """每日优化: 缺口最大用户 → 其活跃产品优化 (上限 3 次 + 冷却)。"""
#     from vibedollar_v2.pipeline.optimizer import (_optimize_available,
#                                                   check_all_users_commitment)
#     today_done, today_keys = _optimize_available()
#     if today_done >= GLOBAL_OPT_ABNORMAL_CAP:
#         return {"triggered": False, "reason": "global abnormal cap"}

#     candidates = check_all_users_commitment()
#     if not candidates:
#         return {"triggered": False, "reason": "no under-fulfilling user"}

#     c = _conn()
#     try:
#         _ensure_opt_tables(c)
#         for s in candidates:
#             if s["api_key"] in today_keys:
#                 continue
            # 该用户 active 产品 (V3: 取有 product_id 的)
#             rows = c.execute(
#                 "SELECT id, product, product_id, tier FROM product_subs "
#                 "WHERE api_key=? AND status='active' AND product_id > 0",
#                 (s["api_key"],)).fetchall()
#             if not rows:
#                 continue
#             sid, product, pid, tier = rows[0]
#             r = optimize_product(pid, product, s["api_key"], tier or s.get("tier", ""), cfg)
#             return {"triggered": r.get("ok", False), "api_key": s["api_key"],
#                     "product": product[:30], **r}
#         return {"triggered": False, "reason": "all candidates exhausted"}
#     finally:
#         c.close()
