#!/usr/bin/env python3
"""扩词/sub 自适应优化器 (方案 v4.1.1, M2 承诺检查 + M3 优化触发)。

稳态/优化态闸门:
  - 稳态: 承诺可兑现 → 用现词/sub 池跑管线, 零扩词成本
  - 优化态: 承诺不兑现 + 活跃 + 观测充足 → LLM 基于表现生成新词 → 替换+备份

2026-09-12 (owner 定调「都清理」): `_conn()` 里的 optimize_log 建表已去掉 ——
该表停写 (最后 2026-09-05 12:13) 且写入代码 (`optimize_daily` 等) 早已注释,
表已 DROP。**原建表在此 = 每日复活点**: 现役 `check_all_users_commitment`
(v3_scheduler run_daily) 每天经 `_conn()` 把它建回来。
现役只剩承诺检查 (只读 product_subs/api_keys/delivered_log); 优化决策归 agent/app。
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path


# ── M2 承诺检查常量 (方案 v4.1.1 决策点) ──
QUOTA_BY_TIER = {"starter": 800, "pro": 3000}
FULFILL_RATIO = 0.9        # projected >= quota × 0.9 → 可兑现 (安全线)
INACTIVE_DAYS = 7          # 最近 N 天无活动 → 不触发优化 (用户不活跃, 非词质量问题)
OPTIMIZE_DAILY_CAP = 3     # 每日优化上限 (防 LLM 反复调)
SAME_KEY_DAILY = 1         # 同一 api_key 每日 ≤1 次 (防单用户占满)
PRODUCT_COOLDOWN = 24 * 3600  # 同一产品优化后 24h 冷却


def _conn():
    # 2026-09-12 (owner 定调「都清理」): optimize_log 建表去掉 —— 表已 DROP,
    # 写入代码 (optimize_daily/optimize_sub_pool) 早已注释; 现役
    # check_all_users_commitment 只读 product_subs/api_keys/delivered_log。
    return db_conn()


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str,
                        ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


# ── M2-A: 承诺兑现检查 ────────────────────────────────
def check_user_commitment(api_key: str) -> dict:
    """单用户承诺检查 (v4.1.1 §4.2):
       projected = delivered_actual / 运行天数 × 当月天数
       运行天数 = now - MAX(最早订阅激活, 月首) (v3: 月中订阅不误判)
       can_fulfill = projected >= quota × 0.9
    """
    conn = _conn()
    try:
        now = time.time()
        month_prefix = time.strftime("%Y-%m")
        month_start = time.mktime(time.strptime(month_prefix + "-01", "%Y-%m-%d"))

        ak = conn.execute("SELECT tier, last_active_at FROM api_keys WHERE api_key=?",
                          (api_key,)).fetchone()
        if not ak:
            return {"api_key": api_key, "error": "no such key"}
        tier, last_active = ak
        quota = QUOTA_BY_TIER.get(tier, 0)
        if quota == 0:
            return {"api_key": api_key, "tier": tier, "quota": 0,
                    "can_fulfill": True, "reason": "free tier no quota"}

        # 活跃过滤 (v2: 防"不领取"污染 — 用户不活跃非词质量问题)
        if last_active:
            days_inactive = (now - time.mktime(
                time.strptime(last_active, "%Y-%m-%d %H:%M:%S"))) / 86400
        else:
            days_inactive = INACTIVE_DAYS + 1  # 从未活跃 → 视为不活跃
        is_active = days_inactive <= INACTIVE_DAYS

        # delivered_actual: 该用户当月 delivered_log 计数
        delivered = conn.execute(
            "SELECT COUNT(*) FROM delivered_log "
            "WHERE api_key=? AND ts >= ?", (api_key, month_prefix + "-01")).fetchone()[0]

        # 运行天数: now - MAX(最早订阅激活, 月首) (v4.1.1 §4.6-4: min(created_at))
        earliest = conn.execute(
            "SELECT MIN(created_at) FROM product_subs WHERE api_key=? AND status='active'",
            (api_key,)).fetchone()[0]
        if earliest:
            try:
                activated = time.mktime(time.strptime(earliest, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                activated = month_start
            run_days = max(1, (now - max(activated, month_start)) / 86400)
        else:
            run_days = max(1, (now - month_start) / 86400)

        month_days = 30  # 近似当月天数
        projected = int(delivered / run_days * month_days)
        can_fulfill = projected >= quota * FULFILL_RATIO
        return {"api_key": api_key, "tier": tier, "quota": quota,
                "delivered_actual": delivered, "run_days": round(run_days, 1),
                "projected": projected, "can_fulfill": can_fulfill,
                "is_active": is_active, "days_inactive": round(days_inactive, 1)}
    finally:
        conn.close()


def check_all_users_commitment() -> list[dict]:
    """遍历 active 订阅用户, 返回不兑现+活跃的 (缺口最大优先)。"""
    conn = _conn()
    try:
        keys = [r[0] for r in conn.execute(
            "SELECT DISTINCT api_key FROM product_subs WHERE status='active'").fetchall()]
    finally:
        conn.close()
    results = []
    for k in keys:
        try:
            s = check_user_commitment(k)
            if not s.get("can_fulfill") and s.get("is_active"):
                results.append(s)
        except Exception:  # noqa: BLE001
            continue
    # 缺口最大优先 (projected/quota 最小)
    results.sort(key=lambda s: s["projected"] / max(1, s["quota"]))
    return results


# ── M2-B: 优化触发 (每日 3 次上限 + 观测门槛) ──────────
# [废弃 2026-09-09] _optimize_available — 原 查询今日已用优化次数与已优化 key 集合 (M2-B 触发闸门) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _optimize_available() -> tuple[int, set[str]]:
#     """今日已用次数 + 今日已优化过的 api_key 集合。"""
#     conn = _conn()
#     try:
#         today = time.strftime("%Y-%m-%d")
#         n = conn.execute("SELECT COUNT(*) FROM optimize_log WHERE date=?",
#                          (today,)).fetchone()[0]
#         keys = {r[0] for r in conn.execute(
#             "SELECT api_key FROM optimize_log WHERE date=?", (today,)).fetchall()}
#         return n, keys
#     finally:
#         conn.close()


# [废弃 2026-09-09] _has_observation — 原 判断产品观测是否充足 (active 订阅+跑过管线+词观测≥3) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _has_observation(product: str) -> bool:
#     """观测门槛 (v4.1.1 §4.2): 产品至少 1 次管线 + 词观测 ≥ MIN_QUERIES(3)。"""
#     conn = _conn()
#     try:
        # 有 active 订阅且跑过管线
#         sub = conn.execute(
#             "SELECT 1 FROM product_subs WHERE product=? AND status='active' "
#             "AND last_run_at != '' LIMIT 1", (product,)).fetchone()
#         if not sub:
#             return False
        # 词观测 ≥ 3 (kw_feedback 有数据; 表不存在/空 → 门槛不过)
#         try:
#             row = conn.execute(
#                 "SELECT MAX(query_count) FROM kw_feedback").fetchone()
#         except sqlite3.OperationalError:
#             return False
#         return bool(row and row[0] and row[0] >= 3)
#     finally:
#         conn.close()


# [废弃 2026-09-09] maybe_optimize — 原 v2 优化触发主路径 (找缺口活跃用户 → LLM 扩词替换写库) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def maybe_optimize() -> dict:
#     """【废弃 · F1 2026-08-21】v2 优化路径 — V3 由 word_optimizer.optimize_product /
#     commitment_guard 接管（全局上限 6, 专属词表体系）。仅 __main__ 调试可触发,
#     生产无调度入口。勿从生产代码调用。
#     """
#     today_done, today_keys = _optimize_available()
#     if today_done >= OPTIMIZE_DAILY_CAP:
#         return {"triggered": False, "reason": "daily cap reached",
#                 "done": today_done}

#     candidates = check_all_users_commitment()
#     if not candidates:
#         return {"triggered": False, "reason": "no under-fulfilling active user"}

    # 跳过: 今日已优化过的 key + 产品 24h 冷却 (偏差2修复: PRODUCT_COOLDOWN 接线)
#     for s in candidates:
#         if s["api_key"] in today_keys:
#             continue
        # 观测门槛: 该用户任一产品有数据
#         conn = _conn()
#         try:
#             products = [r[0] for r in conn.execute(
#                 "SELECT product FROM product_subs WHERE api_key=? AND status='active'",
#                 (s["api_key"],)).fetchall()]
            # 产品冷却: 该 product 最近优化 < 24h → 跳过 (多用户同产品不重复优化)
#             cooled = False
#             for p in products:
#                 last = conn.execute(
#                     "SELECT ts FROM optimize_log WHERE product=? ORDER BY id DESC LIMIT 1",
#                     (p,)).fetchone()
#                 if last and last[0]:
#                     try:
#                         last_ts = time.mktime(time.strptime(last[0], "%Y-%m-%d %H:%M:%S"))
#                         if time.time() - last_ts < PRODUCT_COOLDOWN:
#                             cooled = True
#                             break
#                     except ValueError:
#                         pass
#             if cooled:
#                 continue
#         finally:
#             conn.close()
#         product = products[0] if products else ""
#         if product and _has_observation(product):
            # M3 (2026-08-18): LLM 生成新词 → 替换备份 (1:1 配对) → 记录
#             optimized = llm_optimize_kw_subs(product)
#             n_replaced = 0
#             if optimized.get("new_keywords"):
#                 r = replace_low_value(optimized, product)
#                 n_replaced = r.get("replaced", 0)
#                 print(f"[optimizer] 优化 {s['api_key'][:12]} ({product[:20]}): "
#                       f"替换 {n_replaced} 词, +{r.get('added_kw')} 新词, +{r.get('added_sub')} sub | "
#                       f"{optimized.get('analysis', '')[:60]}")
#             conn = _conn()
#             try:
#                 conn.execute(
#                     "INSERT INTO optimize_log (date, api_key, tier, product, "
#                     "n_new_kw, n_new_sub, n_replaced, ts) VALUES (?,?,?,?,?,?,?,?)",
#                     (time.strftime("%Y-%m-%d"), s["api_key"], s["tier"], product,
#                      len(optimized.get("new_keywords", [])),
#                      len(optimized.get("new_subreddits", [])),
#                      n_replaced, time.strftime("%Y-%m-%d %H:%M:%S")))
#                 conn.commit()
#             finally:
#                 conn.close()
#             return {"triggered": True, "api_key": s["api_key"],
#                     "product": product, "projected": s["projected"],
#                     "quota": s["quota"], "done": today_done + 1,
#                     "n_replaced": n_replaced}
#         elif product:
#             return {"triggered": False, "reason": "no observation yet",
#                     "api_key": s["api_key"]}
#     return {"triggered": False, "reason": "all candidates exhausted today"}


# ── M3: LLM 优化 + 替换备份 + 回滚 (方案 v4.1.1 §4.4/§4.5) ──
ROLLBACK_OBS = 3          # 观察窗口: 新词 query_count >= 3 后评估
ROLLBACK_HIT_RATIO = 0.5  # 新词 hit_rate < 被替换词 hit_rate × 0.5 → 回滚
ROLLBACK_MIN_ABS = 1.0    # 绝对下界: 新词 avg_score < 1 才回滚 (防旧词 avg 极低永不回滚)
OPTIMIZE_N = 5            # 每次生成新词/sub 数量 (2026-08-22 用户定调: 3→5)


# [废弃 2026-09-09] _load_opt_prompt — 原 读取私有 LLM 扩词 prompt (prompts/optimize_kw_subs.md) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _load_opt_prompt() -> str:
#     """读私有优化 prompt (prompts/optimize_kw_subs.md, 保密红线: 不进公开文案)。"""
#     from pathlib import Path as _P
    # 仓库根 = optimizer.py 的 ../../../
#     p = _P(__file__).parent.parent.parent / "prompts" / "optimize_kw_subs.md"
#     if p.exists():
#         return p.read_text(encoding="utf-8")
#     return ""  # prompt 缺失 → 不触发优化


# [废弃 2026-09-09] _build_kw_table — 原 组装关键词表现表 (LLM 优化上下文) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _build_kw_table(product: str, limit: int = 30, product_id: int = 0) -> str:
#     """组装表现表 (v4.1.1 §4.4): 该产品词表关联的 kw_feedback, 按 query_count 排序。

#     2026-08-21 Review F2 修复: product_id>0 时按专属词表过滤 (原: 全局词混入
#     优化上下文 → LLM 新词可能偏离该产品)。
#     """
#     conn = _conn()
#     try:
#         if product_id > 0:
#             rows = conn.execute(
#                 "SELECT f.kw, f.query_count, f.avg_score, "
#                 "COALESCE(f.n_candidates,0) AS n_candidates, "
#                 "COALESCE(f.n_pooled,0) AS n_pooled, f.last_observed FROM product_keywords pk "
#                 "JOIN kw_feedback f ON f.kw = pk.kw "
#                 "WHERE pk.product_id=? AND pk.status='active' AND f.status='active' "
#                 "AND f.query_count > 0 ORDER BY f.query_count DESC LIMIT ?",
#                 (product_id, limit)).fetchall()
#         else:
#             rows = conn.execute(
#                 "SELECT kw, query_count, avg_score, "
#                 "COALESCE(n_candidates,0) AS n_candidates, "
#                 "COALESCE(n_pooled,0) AS n_pooled, last_observed FROM kw_feedback "
#                 "WHERE status='active' AND query_count > 0 "
#                 "ORDER BY query_count DESC LIMIT ?", (limit,)).fetchall()
#     finally:
#         conn.close()
#     lines = ["keyword | queries | avg_score | n_candidates | n_pooled | hit_rate | last_observed"]
#     for kw, qc, avg, nc, np_, obs in rows:
#         hr = round(np_ / nc, 3) if nc else 0
#         lines.append(f"{kw[:50]} | {qc} | {avg:.1f} | {nc} | {np_} | {hr} | {obs[:10]}")
#     return "\n".join(lines) if len(lines) > 1 else "  (no keyword data yet)"


# [废弃 2026-09-09] _get_product_desc — 原 读取产品描述上下文 (product_en/sd_json) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _get_product_desc(product: str, product_id: int = 0) -> str:
#     """读 product_subs 的 product_en/sd_json 作为产品描述上下文 (2026-08-27 B2)。

#     优先按 product_id 查 (同名变体防漏), 兜底按 product 名。
#     描述为空时返回空串 (扩词上下文不含描述, 兼容旧数据)。
#     """
#     try:
#         from vibedollar_v2.pipeline.db import db_conn
#         conn = db_conn()
#         row = None
#         if product_id > 0:
#             row = conn.execute(
#                 "SELECT product_en, sd_json FROM product_subs "
#                 "WHERE product_id=? AND status='active' ORDER BY id DESC LIMIT 1",
#                 (product_id,)).fetchone()
#         if not row:
#             row = conn.execute(
#                 "SELECT product_en, sd_json FROM product_subs "
#                 "WHERE product=? AND status='active' ORDER BY id DESC LIMIT 1",
#                 (product,)).fetchone()
#         if row:
#             parts = []
#             for _p in (row[0] or "", row[1] or ""):
#                 _p = (_p or "").strip()
#                 if _p and _p not in ("''", '"'):
#                     parts.append(_p)
#             if parts:
#                 return "\n".join(parts)[:500]
#     except Exception:  # noqa: BLE001 - 描述读取失败不影响扩词主流程
#         return ""
#     return ""


# [废弃 2026-09-09] _build_sub_table — 原 组装 subreddit 表现表 (LLM 优化上下文) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def _build_sub_table(limit: int = 30) -> str:
#     """构建 subreddit 表现表 (V3 表现, 限 top limit)。"""
#     conn = _conn()
#     try:
#         rows = conn.execute(
#             "SELECT sub, query_count, avg_score, "
#             "COALESCE(n_candidates,0) AS n_candidates, "
#             "COALESCE(n_pooled,0) AS n_pooled, last_observed FROM sub_feedback "
#             "WHERE status='active' AND query_count > 0 "
#             "ORDER BY query_count DESC LIMIT ?", (limit,)).fetchall()
#     finally:
#         conn.close()
#     lines = ["subreddit | queries | avg_score | n_candidates | n_pooled | hit_rate | last_observed"]
#     for sub, qc, avg, nc, np_, obs in rows:
#         hr = round(np_ / nc, 3) if nc else 0
#         lines.append(f"{sub[:40]} | {qc} | {avg:.1f} | {nc} | {np_} | {hr} | {obs[:10]}")
#     return "\n".join(lines) if len(lines) > 1 else "  (no subreddit data yet)"


# [废弃 2026-09-09] llm_optimize_kw_subs — 原 LLM 按表现表生成新词/sub (1:1 配对标记) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def llm_optimize_kw_subs(product: str, product_id: int = 0, direction: str = "normal") -> dict:
#     """LLM 基于表现表生成新词/sub + 标记替换 (1:1 配对)。失败返回空 dict。

#     2026-08-21 Review F2: product_id>0 时优化上下文仅该产品词表 (原全局混词)。
#     2026-08-23 方案 C: direction='scene' → Reddit 求助/推荐场景词模式
#       (连续 2 轮 0 命中词后由 word_optimizer 传入)。
#     """
#     prompt = _load_opt_prompt()
#     if direction == "scene":
#         prompt = (prompt + "\n\n本产品多轮优化仍无 Reddit 帖命中。请改为生成【Reddit 用户求助/推荐场景】的短语: "
#                   "如 \"recommend a tool to schedule posts\" / \"what do you use to post on instagram\" / "
#                   "\"best way to manage social accounts\" — 必须是真实帖子里会出现的口语表达, 不要再生成任何"
#                   " \"vs X\"/\"self hosted\"/部署类词。")
#     if not prompt:
#         return {}
#     try:
#         from pipeline.config import Config
#         from pipeline.llm import call_llm
#         import os as _os
#         from pathlib import Path as _P
        # 环境: 服务 .env 或环境变量
#         cfg = Config(deepseek_key=_os.getenv("DEEPSEEK_API_KEY", ""),
#                      prompt_dir=_P(__file__).parent.parent.parent / "prompts")
        # F2 修复: 该产品词表 (product_id>0) — 全局词不再混入优化上下文
#         kw_table = _build_kw_table(product, product_id=product_id)
#         ctx = (f"## Keyword performance\n{kw_table}\n\n"
#                f"## Subreddit performance\n{_build_sub_table()}\n\n"
#                f"## Product\n{product}")
        # 2026-08-27 (product-description-fix-plan B2): 产品描述上下文 —
        # product_en/sd_json 填充后扩词立即受益 (无描述则原样)
#         _desc = _get_product_desc(product, product_id)
#         if _desc:
#             ctx += f"\n## Product description\n{_desc}"
#         prompt_filled = prompt.replace("{kw_table}", kw_table) \
#                               .replace("{sub_table}", _build_sub_table()) \
#                               .replace("{product}", product) \
#                               .replace("{n}", str(OPTIMIZE_N))
#         result = call_llm(prompt_filled, ctx, cfg, timeout=60)
#         if not isinstance(result, dict) or result.get("error"):
#             return {}
#         out = {
#             "analysis": str(result.get("analysis", "")),
#             "new_keywords": [str(k) for k in (result.get("new_keywords") or [])],
#             "new_subreddits": [str(s) for s in (result.get("new_subreddits") or [])],
#             "replace_keywords": [str(k) for k in (result.get("replace_keywords") or [])],
#             "replace_subreddits": [str(s) for s in (result.get("replace_subreddits") or [])],
#         }
#         return out
#     except Exception as _e:  # noqa: BLE001 — 优化失败不崩 (下轮再试)
#         print(f"[optimizer] LLM 优化失败: {_e}")
#         return {}


# [废弃 2026-09-09] replace_low_value — 原 v2 低效词替换写入 (备份/retire/新词入池) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def replace_low_value(optimized: dict, product: str) -> dict:
#     """【废弃 · F1 2026-08-21】v2 词替换 — 写 v2 表 (keyword_monitor/kw_feedback),
#     勿从生产调用 (V3 由 word_optimizer 接管)。
#     """
#     conn = _conn()
    # 建 kw_backup 表 (幂等)
#     conn.execute("""CREATE TABLE IF NOT EXISTS kw_backup (
#         id INTEGER PRIMARY KEY AUTOINCREMENT,
#         kw TEXT NOT NULL, avg_score REAL DEFAULT 0,
#         n_candidates INTEGER DEFAULT 0, n_pooled INTEGER DEFAULT 0,
#         hit_rate REAL DEFAULT 0, replaced_by TEXT DEFAULT '',
#         product TEXT DEFAULT '', replaced_at TEXT DEFAULT '',
#         status TEXT DEFAULT 'pending')""")
#     conn.commit()
#     now = time.strftime("%Y-%m-%d %H:%M:%S")
#     replaced, added_kw, added_sub = 0, 0, 0
#     try:
        # 1:1 配对替换 (min 裁剪防御)
#         n_pairs = min(len(optimized.get("replace_keywords", [])),
#                       len(optimized.get("new_keywords", [])))
#         for i in range(n_pairs):
#             old_kw = optimized["replace_keywords"][i].strip()
#             new_kw = optimized["new_keywords"][i].strip().lower()
#             if not old_kw or not new_kw or old_kw == new_kw:
#                 continue
            # 备份旧词 (查旧词表现)
#             row = conn.execute(
#                 "SELECT avg_score, COALESCE(n_candidates,0), COALESCE(n_pooled,0) "
#                 "FROM kw_feedback WHERE kw=?", (old_kw,)).fetchone()
#             if row:
#                 avg, nc, np_ = row
#                 hr = round(np_ / nc, 3) if nc else 0
#             else:
#                 avg, hr = 0, 0
#             conn.execute(
#                 "INSERT INTO kw_backup (kw, avg_score, n_candidates, n_pooled, hit_rate, "
#                 "replaced_by, product, replaced_at, status) VALUES (?,?,?,?,?,?,?,?,'pending')",
#                 (old_kw, avg, nc if row else 0, np_ if row else 0, hr, new_kw, product, now))
            # 旧词 retire
#             conn.execute("UPDATE kw_feedback SET status='retired' WHERE kw=?", (old_kw,))
            # 新词入池 (keyword_monitor active + source_products=product)
#             conn.execute(
#                 "INSERT OR IGNORE INTO keyword_monitor (kw, source_products, avg_hit, "
#                 "query_count, last_observed, status, created_at) "
#                 "VALUES (?,?,0,0,?,'active',?)",
#                 (new_kw, product, now, now))
            # 新词进 kw_feedback (供后续观测)
#             conn.execute(
#                 "INSERT OR IGNORE INTO kw_feedback (kw, angle, query_count, hit_count, "
#                 "avg_score, last_observed, status, n_candidates, n_pooled) "
#                 "VALUES (?,?,0,0,0,?,'active',0,0)",
#                 (new_kw, f"opt:{product[:20]}", now))
#             replaced += 1
        # 新增词 (无配对, 直接入池)
#         for new_kw in optimized.get("new_keywords", []):
#             new_kw = new_kw.strip().lower()
#             if not new_kw:
#                 continue
#             conn.execute(
#                 "INSERT OR IGNORE INTO keyword_monitor (kw, source_products, avg_hit, "
#                 "query_count, last_observed, status, created_at) "
#                 "VALUES (?,?,0,0,?,'active',?)",
#                 (new_kw, product, now, now))
#             conn.execute(
#                 "INSERT OR IGNORE INTO kw_feedback (kw, angle, query_count, hit_count, "
#                 "avg_score, last_observed, status, n_candidates, n_pooled) "
#                 "VALUES (?,?,0,0,0,?,'active',0,0)",
#                 (new_kw, f"opt:{product[:20]}", now))
#             added_kw += 1
        # sub 替换 (无备份, 直接换池 — v4.1.1 明确)
#         for old_sub in optimized.get("replace_subreddits", []):
#             conn.execute("UPDATE sub_feedback SET status='retired' WHERE sub=?",
#                          (old_sub.strip().lstrip("r/"),))
#         for new_sub in optimized.get("new_subreddits", []):
#             ns = new_sub.strip().lstrip("r/")
#             if not ns:
#                 continue
#             conn.execute(
#                 "INSERT OR IGNORE INTO sub_feedback (sub, query_count, hit_count, "
#                 "avg_score, last_observed, status) VALUES (?,0,0,0,?,'active')",
#                 (ns, now))
#             added_sub += 1
#         conn.commit()
#         return {"replaced": replaced, "added_kw": added_kw, "added_sub": added_sub}
#     finally:
#         conn.close()


# [废弃 2026-09-09] rollback_check — 原 v2 新词表现差自动回滚旧词 — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def rollback_check() -> dict:
#     """【废弃 · F1 2026-08-21】v2 回滚 — V3 由 word_optimizer.rollback_pending 接管,
#     勿从生产调用。
#     """
#     conn = _conn()
#     try:
#         now = time.strftime("%Y-%m-%d %H:%M:%S")
#         try:
#             backups = conn.execute(
#                 "SELECT id, kw, hit_rate, replaced_by, product FROM kw_backup "
#                 "WHERE status='pending'").fetchall()
#         except sqlite3.OperationalError:
#             return {"rolled_back": [], "kept": []}
#         rolled_back, kept = [], []
#         for bid, old_kw, old_hr, new_kw, product in backups:
            # 观察期: 新词 query_count
#             nq = conn.execute("SELECT query_count FROM kw_feedback WHERE kw=?",
#                               (new_kw,)).fetchone()
#             if not nq or nq[0] < ROLLBACK_OBS:
#                 continue  # 观察未满
#             nr = conn.execute(
#                 "SELECT avg_score, COALESCE(n_candidates,0), COALESCE(n_pooled,0) "
#                 "FROM kw_feedback WHERE kw=?", (new_kw,)).fetchone()
#             new_avg, new_nc, new_np = nr if nr else (0, 0, 0)
#             new_hr = round(new_np / new_nc, 3) if new_nc else 0
            # v4.1.1 §4.5 判定: 新词 hit_rate 明显差于旧词 且 新词绝对差 (avg<1)
            # 边界修正 (M3 实测): 旧词 hit_rate=0 时 old_hr×0.5=0, new_hr<0 永不成立
            # → 用 OR 而非 AND 的 min_abs: 新词 avg<1 (基本无产出) 也应回滚
#             worse_than_old = old_hr > 0 and new_hr < old_hr * ROLLBACK_HIT_RATIO
#             absolutely_bad = new_avg < ROLLBACK_MIN_ABS
#             if (worse_than_old or absolutely_bad) and new_hr < max(0.05, old_hr * ROLLBACK_HIT_RATIO):
                # 回滚: 恢复旧词 active, 新词 retire
#                 conn.execute("UPDATE kw_feedback SET status='active' WHERE kw=?", (old_kw,))
#                 conn.execute("UPDATE kw_feedback SET status='retired' WHERE kw=?", (new_kw,))
#                 conn.execute("UPDATE kw_backup SET status='rolled_back', replaced_at=? WHERE id=?",
#                              (now, bid))
#                 rolled_back.append(old_kw)
#             else:
#                 conn.execute("UPDATE kw_backup SET status='kept' WHERE id=?", (bid,))
#                 kept.append(new_kw)
#         conn.commit()
#         return {"rolled_back": rolled_back, "kept": kept}
#     finally:
#         conn.close()


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        for s in check_all_users_commitment():
            print(f"  {s['api_key'][:16]:18} {s['tier']:8} "
                  f"delivered={s['delivered_actual']} projected={s['projected']} "
                  f"quota={s['quota']} active={s['is_active']}")
    # [废弃 2026-09-09] __main__ 默认分支 (maybe_optimize 调试执行) — 原 __main__ 无参数默认分支 (调试执行 maybe_optimize 写库优化; status 子命令保留) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
#     else:
        # F1 警告: maybe_optimize 已废弃 (V3 由 word_optimizer 接管), 仅调试
#         print("【废弃路径警告 F1】maybe_optimize 已废弃 — 仅用于调试, 勿在生产使用")
#         r = maybe_optimize()
#         print(r)
