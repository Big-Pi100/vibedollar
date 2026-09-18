#!/usr/bin/env python3
"""C3·P1 浅池达标 + C4·P2 深池 取货 (2026-09-11/12) —— **默认 dry-run**。

目标 (docs/sub-catalog-capacity-pull-plan-20260911.md §3.3):
  **P1 浅池达标**: 每个 sub 的库内帖数补到封顶口径目标 ——
      目标帖数 = min(posts_90d, cap(subscribers))
        subscribers ≥ 100k → cap 800 · ≥ 20k → 1,500 · 其余 → `--small-cap`(2026-09-16 起默认 **300**)
  **P2 深池**: 清单引用 / 近 7 天交付命中的 **hot** sub —— **与 P1 同一套目标口径**
      (帖 = min(posts_90d, 分档帽) / 评论 = 分档帽) + 评论通道 (`--comments` / `--both`)。
      ⚠️ 2026-09-16 owner: `--cap-hot` **已删除** (它把 hot 档帖目标强推 3000, 而保留上限是
      档位帽 → "拉了又删"; 且与"帖/评一套机制"直接冲突)。hot 仍然只是一个**优先级/排序**维度。

排序 (§3.6 取货优先级, 与 tick 的价值分层一致):
  hot(清单引用 ∪ 近 7 天交付) > warm(近 30 天入池) > tail, 同层按 posts_90d 降序。

预算护栏 (2026-09-11 实测教训):
  · ArcticShift 可持续 ~1,800–2,000 请求/小时, 而 **tick 拉取 ~212/h + C2 体量回填 ~950/h**
    已占大半 → `--apply` 时若检测到 C2 回填在跑, 直接拒绝, 除非 `--allow-concurrent`;
  · `--max-requests` 硬预算; `--min-interval` 按页塑形; 撞 429 → 停批退出 (exit 3), 重跑自动续。

用法 (服务器, /opt/vibedollar; 未跑完时**缺口就是游标**, 反复调用即续跑):
    # 计划 (默认 dry-run):
    python -m scripts.shallow_pool_sweep                    # P1 全量
    python -m scripts.shallow_pool_sweep --tier hot --both --json                   # P2
    # 执行:
    python -m scripts.shallow_pool_sweep --apply --max-requests 1500 --min-interval 2.5
    python -m scripts.shallow_pool_sweep --apply --tier hot --both \
        --max-requests 1500 --min-interval 2.5

完成判据 (2026-09-16 起, 看守的接力靠它):
    · **手工/临时调用**: 不看判据 —— 缺口就是游标, 反复调用即续跑 (旧行为, 不变)。
    · **看守 (--sweep-round)**: 判据 = **计划内 sub 全部扫过一遍** (不是"缺口=0")。
      缺口口径对一批 sub 结构上关不上 —— target 来自 sub_catalog.posts_90d, 而
      该值是 C2 试拉 100 条的外推, **高估**真实可获取量 (实测: P1 计划 79 个
      hot sub / 203 请求, 但 88% 的取货行是"入库 0")。于是旧判据
      `待补 sub=0` 永不成立 → 看守空转到 400 轮上限 → **P2 永远排不上**。
      轮转模式做两件事: ①按 sub 名升序分段执行 + 游标存 pd_cursor (预算被截断
      也能保证前进; 优先级序下高优 sub 恒在队首, 队尾永远到不了 —— P2 计划
      8,409 请求 > 单轮 1,500, 实测正是如此); ②扫完一遍打印
      `[P] 本轮扫完` 并把游标回绕。看守据此结束该阶段。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from vibedollar_v2.pipeline import post_store
from vibedollar_v2.pipeline.db import db_conn
# B1 (2026-09-17): 评论量纲的**唯一公式**在 backfill_sub_catalog.estimate_dimensions
#   (窗口求和 × 外推)。取货腿"顺带回写"必须复用它, 不许在这里另写一套 (口径会漂)。
from scripts.backfill_sub_catalog import estimate_dimensions

# ⚠️ 下面这两个帽**同时是保留上限** (post_store 的 cleanup 按它们裁) —— 2026-09-16 owner 决策 A:
#    "保留上限 = 该 sub 的取货帽" (硬约束①: 否则拉进来下一轮就被删, 白烧上游额度)。
#    所以**只能从 post_store 取**, 不许在这里另写字面量 (改一边 = 数据被误删或白烧额度)。
DEFAULT_SMALL_CAP = post_store.SHALLOW_KEEP_TOP   # 非 deep (<20k 订阅) 拉取帽 = 保留上限 (300)
                                                  # 实测: 目标帖数合计 12,197,967 → 10,000,684 (-18%);
                                                  # 受影响 (<20k 订阅 且 p90>300) 的 sub 3,693 个。
# ⚠️ 2026-09-16: `DEFAULT_HOT_CAP`(3000) 与 `--cap-hot` **已删除** —— hot 档不再有
#    独立目标帽 (它曾是"两套机制"的最后一处: 帖目标 3000 vs 保留上限 800/1500)。
# ⚠️ 评论**不再有独立帽** (2026-09-16 owner: "一直强调对齐 post 机制, 你还是搞两套机制"):
#    评论目标 = 与帖**同一套分档帽** (300/1500/800) —— 见 _comment_target()。
#    --comment-cap 只剩"一次性覆盖"用途, 默认 0 = 按档位。
#
# ── 目标量纲的窗口**按 tier** (P1-2, 2026-09-17) ──────────────────────────────
# 目标 = min(**该窗口的**量纲, 分档帽)。窗口是**按 tier 给的单一事实源**, 且与 `--days` 同源:
# 目标用哪个窗口的量纲, 取货窗就必须覆盖那个窗口, 否则缺口永不闭合 (unified §7 ③:
# "只改 --days 不改目标量纲 = 缺口永不闭合"; 两个轴必须同上)。
#   实测口径 (unified §3.3 结论 2/4): P1/P2 的 **90 天由量纲决定, 不是漏改** ——
#   "浅"在帖上体现在「帽值 + 保留窗」上, 不在 P1/P2 的窗上 (故 P1-3 `--days` 按 tier 已撤回)。
#   两个 tier 现在**都是 90**; 仍写成表, 是为了让那条被撤回的 policy ("非 deep 只补 7 天",
#   unified §7 ⑤) 日后若要做时**只改这一处**: 目标量纲换成 posts_7d/comments_7d,
#   取货窗 (--days) 随 main() 的守卫一起动 —— 结构上不可能只改一个轴。
TIER_DIM_WINDOW = {"deep": 90, "shallow": 90}
PAGE = 100
# B1 (2026-09-17): 取货时"顺带回写评论量纲"的**最小样本** —— 少于这个行数就跳过。
#   为什么: estimate_dimensions 在样本 span 很小时会按 窗口/span 外推 (span 下限 0.5 天 → 最多 ×180),
#   1-2 帖的样本算出来的量纲比 -1 (未知) 更糟 —— 它会让 P1-2 的评论目标定得过低。
COMMENT_DIM_MIN_SAMPLE = 10
# 2026-09-13 (owner: "P2② 改成深度口径"): 深池评论通道按 **原始行** 取货 —
# 原实现 `cap = comment_deficit`(还差多少条) 会落在"已存最新 N 条"的重复窗内
# → upsert 新增 0 → 每轮重复、永不推进 (实测 bjj have=2953/c_def=47 →
# 只拉 47 原始行, 全是库内已有的)。改为按 **请求预算** 翻页, 且必须翻过已存前缀。
DEEP_COMMENT_PAGES = 40        # 深池每 sub 每轮原始行上限 (40 页 ≈ 4000 行)
SUB_REQ_CAP = 120               # 单 sub 单次运行请求上限 (防大 sub 独占预算)


def _c2_running() -> bool:
    try:
        r = subprocess.run(["pgrep", "-f", "scripts.backfill_sub_catalog"],
                           capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except Exception:  # noqa: BLE001 — 检测失败不阻塞 (当作没在跑)
        return False


def _band_cap(subscribers: int, small_cap: int) -> int:
    """**唯一的分档帽**: 帖的目标帽、帖的保留上限、评论的目标帽、评论的保留上限, 全是它。

    与 post_store.keep_cap_for_subscribers() 同源 (仅多一个运行期 small_cap 覆盖);
    test_retention_ceiling.py 的 T0e 用订户网格交叉断言两者一致。
    """
    s = int(subscribers or 0)
    if s >= post_store.SUB_BAND_100K:
        return post_store.SUB_CAP_100K
    if s >= post_store.SUB_BAND_20K:
        return post_store.SUB_CAP_20K
    return int(small_cap)


def dim_window_days(is_deep: bool) -> int:
    """该 tier 的目标量纲窗口 (天): deep / 非 deep 见 TIER_DIM_WINDOW。"""
    return int(TIER_DIM_WINDOW["deep" if is_deep else "shallow"])


def _dim_value(v_main, v_7d, window_days: int):
    """按窗口取量纲值; 未知 (None / 负数) 原样返回 -1 (调用方据此回退或跳过)。"""
    v = v_7d if int(window_days) == 7 else v_main
    return -1 if v is None else int(v)


def _catalog_columns(conn) -> set:
    """sub_catalog 现有列名 (探测失败 → 空集 = 一律按"缺列"处理)。

    P0-3 的四列量纲由 `post_store._pg_ensure_schema` 补; 但老库/测试库可能还没有 ——
    缺列时当"未知" (-1) 而不是让整份计划崩掉 (与下面 have_c/product_sub_list 的防御一致)。
    sqlite 分支只服务测试 (PG 走 information_schema)。
    """
    try:
        return {str(r[0]) for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='sub_catalog'").fetchall()}
    except Exception:  # noqa: BLE001 — sqlite / 老库
        pass
    try:
        return {str(r[1]) for r in conn.execute(
            "PRAGMA table_info(sub_catalog)").fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def eff_days_for_dim(days: int) -> int:
    """取货窗抬齐到目标量纲窗 (P1-2 守卫; unified §7 ③ "两个轴必须同上")。

    目标用 90 天量纲却只取 7 天 → 缺口永不闭合 (每轮空转、入库 0)。只抬不压:
    P1-3 ("非 deep 只补 7 天") 已撤回, 那是新 policy 而非 bug 修复。
    """
    return max(int(days), max(dim_window_days(True), dim_window_days(False)))


def _comment_target(subscribers: int, small_cap: int, override: int = 0,
                    comments_90d: int = -1, window_days: int = 90,
                    comments_7d: int = -1) -> int:
    """评论目标 = **与帖同一套**: min(该 tier 窗口的量纲, 分档帽) (P1-2, 2026-09-17)。

    - override > 0        → 显式一次性覆盖 (会超过保留上限, 只在明确要深挖时用)
    - 量纲已知 (>= 0)      → min(量纲, 帽)   ← P1-2 的核心
    - 量纲未知 (< 0, C2 还没量到这个 sub) → **回退纯帽** (= 改前行为, 零回归;
      铺满前 unified §3.2 说的"对没量体的 sub 仍退化成纯帽"就是这条)

    为什么必须带量纲 (unified §3.2 实测): 50.7% (17,680/34,899) 的 sub 90 天评论量 < 300
    → 目标是纯帽时**永远差着** → 每个 pass 白跑约 1 页、入库 0。量纲已知后目标 = 它真有的
    那么多, 缺口自然闭合 (量纲=0 → 目标 0 → 该 sub 不再产生任何评论请求)。
    """
    if int(override or 0) > 0:
        return int(override)
    cap = _band_cap(subscribers, small_cap)
    c = _dim_value(comments_90d, comments_7d, window_days)
    if c < 0:            # 未知 → 纯帽 (与 P0-3 之前完全一致)
        return cap
    return min(c, cap)


def _target(subscribers: int, posts_90d: int, small_cap: int,
            posts_7d: int = -1, window_days: int = 90) -> int:
    """封顶口径目标帖数 (§2.2) = min(**该 tier 窗口的**帖量纲, 分档帽)。

    P1-2: 窗口按 tier (dim_window_days) —— 默认 90 天读 posts_90d; 窗口若配成 7 天
    则读 posts_7d (取货窗随之 = 7, 两轴同源, 见 TIER_DIM_WINDOW)。
    量纲未知 (C2 未体检 / 缺列, -1) → 0 (跳过: 无依据的取货纯白烧额度)。

    分档值来自 post_store (与保留上限**同源** —— 见文件头注释); small_cap 只是
    "小档"的运行期覆盖 (--small-cap, 默认 = post_store.SHALLOW_KEEP_TOP)。
    """
    p = _dim_value(posts_90d, posts_7d, window_days)
    if p <= 0:
        return 0
    return min(p, _band_cap(subscribers, small_cap))


def fetch_window(oldest_stored: int, now_ts: int, days: int) -> dict:
    """B2-a: 该 sub 还缺的那段取货窗 → {"mode","before","days"} (纯函数, 可单测)。

    背景 (2026-09-17 实测, owner "开始"): 原实现对帖是"从最新往回翻 deficit 行" —— 而缺的
    恰恰是**更老**的, 于是历史 5,380 次帖取货里 **91% 的行是重复的、41% 的取货入库 0 行**;
    评论侧把 `raw = have + 缺口` 刻意翻过已存前缀, 也白拉 54% 的行。
    现在改成传 `before = 自己已存的最老时间`, **只拉更老那一段** → 一页都不重复。

    三种模式:
      · "newest"  —— 没有存量/不知道 (<=0) → 按老行为从最新拉 (days 原样);
      · "covered" —— 已存最老 <= 窗口下界 → **整窗都有**, 缺口是"供给不足"(C2 外推高估),
                     再拉只会重复 → 调用方**直接跳过** (这就是那 41% 零入库请求的来源);
      · "older"   —— 拉 [窗口下界, 已存最老) 这一段, days 收到实际跨度。
    """
    win_start = int(now_ts) - int(days) * 86400
    o = int(oldest_stored or 0)
    if o <= 0:
        return {"mode": "newest", "before": None, "days": int(days)}
    if o <= win_start:
        return {"mode": "covered", "before": None, "days": int(days)}
    span = -(-(o - win_start) // 86400)          # ceil 除法 (不引 math)
    return {"mode": "older", "before": o, "days": max(1, min(int(days), span))}


def plan(conn, *, small_cap: int = DEFAULT_SMALL_CAP, tier: str = "all",
         limit: int = 0,
         comments: bool = False, comment_cap: int = 0, days: int = 90) -> list[dict]:
    """算"每个 sub 还差多少"的取货计划 (只读)。

    (原 override_cap/--cap-hot 已删 —— 目标帽只有 _band_cap() 一处, 见文件头。)
    comments=True    → 追加评论通道缺口。**评论目标 = 与帖同一套**: 先看该 tier 窗口的量纲
                       (comments_90d / comments_7d), 未知才回退纯帽; comment_cap > 0 时按
                       显式值一次性覆盖 (见 _comment_target)。
    P1-2 (2026-09-17): 量纲窗口按 tier (dim_window_days), 帖评同源同窗。
    """
    # 2026-09-16 (注释纠错): 原注释写"post_store.sub / comment_store.sub 都是归一化
    # 小写"—— **是错的**, 且误导过一次排查。事实: sub 入库取**上游回包**的
    # subreddit (norm_sub 只剥 r/ 前缀, 不小写), 线上 post_store 52.2% 行
    # sub <> lower(sub) (3,345,586/6,403,242), comment_store 67,166 行。
    # 这里**必须** lower() 归并: 同一个 sub 的两种写法是同一份货, 不归并会把
    # 已有语料当成"缺"→ 重复取货。sub_catalog.display_name 同样是原始名
    # (catalog 来源既有上游驼峰也有用户输入的小写)。
    # B2-a (2026-09-17): 顺带取**已存最老帖时间** —— 取货时用它当 before, 只拉更老那段缺口。
    #   (原实现对帖是"从最新往回翻 deficit 行", 缺的却在更老一侧 → 91% 重复 / 41% 零入库。)
    have: dict[str, int] = {}
    have_oldest: dict[str, int] = {}
    for _r in conn.execute('SELECT sub, COUNT(1), MIN(created_utc) FROM post_store '
                           'GROUP BY sub').fetchall():
        _k = str(_r[0]).lower()
        have[_k] = int(_r[1] or 0)
        have_oldest[_k] = int(_r[2] or 0)
    have_c = {}
    if comments:
        try:
            have_c = {str(r[0]).lower(): int(r[1]) for r in conn.execute(
                "SELECT sub, COUNT(1) FROM comment_store GROUP BY sub").fetchall()}
        except Exception:  # noqa: BLE001 — 评论表缺失 → 评论通道视为全缺
            have_c = {}
    hot: set[str] = set()
    warm: set[str] = set()
    try:
        hot |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(sub) FROM product_sub_list").fetchall()}
    except Exception:  # noqa: BLE001
        pass
    try:
        d7 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
        hot |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(subreddit) FROM lead_pool "
            "WHERE status='delivered' AND delivered_at >= ?", (d7,)).fetchall()}
    except Exception:  # noqa: BLE001
        pass
    d30 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
    try:
        warm |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(subreddit) FROM lead_pool "
            "WHERE created_at >= ?", (d30,)).fetchall()}
    except Exception:  # noqa: BLE001
        pass
    # 2026-09-13 深度口径: deep tier 的评论保留是 90 天 (条数帽 30000) → 值得深挖;
    # 非 deep (low/high) 的保留是"最新 c_tgt 条" (c_tgt = 与帖同一套分档帽) → 深挖出的
    # 更老评论会被 cleanup_comments 删掉 → 仍用条数口径 (与保留规则一致)。
    deep_subs: set[str] = set()
    try:
        deep_subs = {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(sub) FROM sub_reserve WHERE tier='deep'").fetchall()}
    except Exception:  # noqa: BLE001
        pass
    oldest_utc: dict[str, int] = {}
    try:
        # P2 (2026-09-18, owner 已同意): **评论时间基准统一兜底** ——
        #   created_utc=0 的存量行 (6.6% = 33,270/504,501) 用 fetched_at 兜底。
        #   表达式**只有一处** (post_store.comment_ts_expr), 不许在这里手写 ——
        #   旧写法 `MIN(created_utc) ... WHERE created_utc > 0` 会把"时间列全 0"的
        #   sub 判成**从未覆盖** → 每轮都重翻 DEEP_COMMENT_PAGES 页深挖 (白烧请求),
        #   而 deep 口径正是**拿这个值**决定要不要再拉的 (见下面 _old > _cut)。
        #   fetched_at 只会**晚于**真实 created_utc → 保守下界 (宁可少算覆盖, 不假绿)。
        _cts = post_store.comment_ts_expr(conn=conn)
        for r in conn.execute(
                "SELECT lower(sub) AS s, MIN(%s) FROM comment_store "
                "WHERE %s > 0 GROUP BY 1" % (_cts, _cts)).fetchall():
            oldest_utc[str(r[0]).lower()] = int(r[1] or 0)
    except Exception as _ts_e:  # noqa: BLE001 — 老库无该列 → 视为全部未覆盖 (会重拉一次)
        # 静默降级 = 兜底没生效却看不出来 (本仓最忌讳的"看不见的降级") → 打一行 stderr。
        print("[P] 评论最老时间读取失败 (本轮按'全部未覆盖'处理): %s" % str(_ts_e)[:80],
              file=sys.stderr)
        oldest_utc = {}
    _now_ts = int(time.time())
    cols = _catalog_columns(conn)

    def _c(name: str) -> str:
        """量纲列表达式 (缺列 → 字面量 -1 = 未知)。"""
        return ("COALESCE(%s,-1)" % name) if name in cols else "-1"

    rows = conn.execute(
        "SELECT display_name, COALESCE(subscribers,0), %s, %s, %s, %s "
        "FROM sub_catalog WHERE COALESCE(display_name,'') <> ''"
        % (_c("posts_90d"), _c("posts_7d"),
           _c("comments_90d"), _c("comments_7d"))).fetchall()
    out = []
    for sub, subs_n, p90, p7, c90, c7 in rows:
        key = str(sub or "").lower()
        wd = dim_window_days(key in deep_subs)     # ← P1-2: 量纲窗口按 tier
        tgt = _target(subs_n, p90, small_cap, p7, wd)
        if tgt <= 0:
            continue
        t = 2 if key in hot else (1 if key in warm else 0)
        if tier == "hot" and t < 2:
            continue
        if tier == "warm" and t < 1:
            continue
        cur = have.get(key, 0)
        p_def = max(0, tgt - cur)
        have_n = have_c.get(key, 0)
        c_def = 0        # 条数口径缺口 (非 deep 用; 也是报告口径)
        c_req = 0
        c_raw = 0        # **原始行** 取货上限 (0 = 不拉评论) — 见 DEEP_COMMENT_PAGES 注释
        c_mode = ""
        if comments:
            c_tgt = _comment_target(subs_n, small_cap, comment_cap, c90, wd, c7)
            if key in deep_subs:
                # 深度口径 (2026-09-13 owner 定调): 覆盖到 now - days 才算够。
                # created_utc=0 (存量行/未落库) 一律视为"未覆盖" → 重拉一次建立深度。
                # (删这条"新鲜度 vs 深度分工" = P2-2; 前置 P1-1 已上线, 先观察 1-2 周。)
                # P1-2 闸门: 量纲**已知且为 0** (这个 sub 90 天内就没有评论) → 别翻 40 页。
                _cut = _now_ts - int(days) * 86400
                _old = int(oldest_utc.get(key) or 0)
                if _dim_value(c90, c7, wd) == 0:
                    c_mode = ""
                    c_raw = 0
                    c_req = 0
                elif have_n == 0 or _old == 0 or _old > _cut:
                    c_mode = "depth"
                    c_raw = DEEP_COMMENT_PAGES * PAGE
                    c_req = DEEP_COMMENT_PAGES
            else:
                # 非 deep (low/high): 保留规则 = 最新 min(该 tier 量纲, 帽) 条 (P1-2 前是纯帽)
                # → 条数口径。**原始行 = 已存前缀 + 缺口**: 取货从最新往回翻, 只取"缺口"行
                # 会全落在已存前缀内 (bjj have=2953/缺 47 → 47 行全是 dupes →
                # 新增 0 永不推进); 必须翻过前缀才能拿到更老的那 47 条。
                c_def = max(0, int(c_tgt) - have_n)
                c_raw = (have_n + c_def) if c_def else 0
                c_req = min(SUB_REQ_CAP, (c_raw + PAGE - 1) // PAGE) if c_raw else 0
                c_mode = "count" if c_def else ""
        if p_def <= 0 and c_raw <= 0:
            continue
        p_req = min(SUB_REQ_CAP, (p_def + PAGE - 1) // PAGE) if p_def else 0
        out.append({"sub": sub, "tier": t, "subscribers": int(subs_n or 0),
                    "dim_window": wd, "posts_90d": int(p90), "posts_7d": int(p7),
                    "post_oldest": int(have_oldest.get(key) or 0),
                    "comment_oldest": int(oldest_utc.get(key) or 0),
                    "target": tgt, "have": cur,
                    "deficit": p_def, "requests": p_req,
                    "comments_90d": int(c90), "comments_7d": int(c7),
                    "comment_target": int(c_tgt) if comments else 0,
                    "comment_have": have_n, "comment_deficit": c_def,
                    "comment_requests": c_req, "comment_raw": c_raw,
                    "comment_mode": c_mode,
                    "requests_all": p_req + c_req})
    out.sort(key=lambda x: (-x["tier"], -x["posts_90d"], x["sub"]))
    return out[:limit] if limit else out


# ── 本轮轮转游标 (2026-09-16 owner 决策: 完成判据 = "扫过一遍", 不是"缺口=0") ──
# 为什么必须换判据 (实测):
#   P1 的计划是"缺口驱动"的 —— 缺口 = target - have, 而 target 来自 sub_catalog.
#   posts_90d (C2 体检时的试拉结果)。对一批 sub, 该值**高估了真实可获取量**
#   (试拉到 100 条就外推), 于是缺口永远关不上: 实测 P1 计划 = 79 个 hot sub /
#   203 请求 (一整轮预算 1500 都装得下), 但 88% 的 ✓ 行是"入库 0" →
#   `待补 sub=0` 结构上不可达 → 看守 run_until_done 空转到 400 轮上限,
#   **阶段5 P2 永远排不上** (实测 P1 已循环 13+ 轮, P2 一次没跑过)。
#   P2 更重: 实测 171 个 hot sub / 8,409 请求 (帖 2,849 + 评 5,560) ≈ 6.0 小时,
#   而单轮预算 1500 → 一整轮覆盖不了, 且计划按 (tier, posts_90d) 排序 →
#   每轮都从**队首**重来, 队尾永远到不了 (即使换成"扫完一遍"判据也照样饿死)。
# 所以两件事一起做:
#   ① **游标**: 轮转模式下按 sub 名**升序**执行 (放弃 pass 内的 posts_90d 优先序 ——
#      覆盖优先; tier 过滤仍由 --tier 决定), 游标只存"已连续覆盖到哪个键",
#      每轮推进一段互不重叠的区间 → 预算被截断也能保证前进。
#   ② **判据**: 游标越过计划里最大的键 且 无待重试 → 打印 "[P] 本轮扫完"。
#      看守据此结束该阶段 (而不是等一个永远不来的 `待补 sub=0`)。
# 游标存 pd_cursor (现成 KV 表, 不新增表/不改 schema —— 09-13 DDL 事故的教训);
# 键带 (tier, 通道) 维度, 免得 P1(--tier hot 仅帖) 的游标把 P2(--both) 的 sub 跳过。
# 只在 --sweep-round 下启用: 手工/临时调用行为完全不变 (不会被历史游标跳过)。
SWEEP_RETRY_MAX = 3              # 同一 sub 连续失败重试上限 (超过则放弃并**前进**)


def sweep_cursor_key(tier: str, do_posts: bool, do_comments: bool) -> str:
    mode = ("both" if (do_posts and do_comments)
            else ("comments" if do_comments else "posts"))
    return "sweep_cur:%s:%s" % (tier, mode)


def sweep_state_new() -> dict:
    """游标状态。前两个是**控制**(判据用), 后四个是**观测** (巡检 §11 读它)。

    2026-09-16 owner: "复核一次游标推进和入库量在巡检中检视" —— 游标只写盘一次/轮,
    光有 cur 看不出"是不是在推进"、更看不出"这一轮到底入库了多少"。故一并落:
      at        上次保存时刻 (ISO) —— 距今多久 = 这轮跑了多久/是否卡死
      rounds    已**完成**的遍数 (扫完一遍 +1) —— 单调递增 = 推进的铁证
      subs_last 上一轮处理的 sub 数 (vs 计划总数 = 进度条)
      new_last  上一轮**入库总条数** —— 取货在跑却整轮 0 入库 = 空转 (P1 那个 92% 形态)
    """
    return {"cur": "", "fail": {}, "at": "", "rounds": 0,
            "subs_last": 0, "new_last": 0}


def sweep_todo(pl: list, state: dict) -> list:
    """本轮要处理的 sub —— **按 sub 名升序** (见上方①)。

    fail 里的 sub 无条件入选 (它们都在 cur 之前, 排序后自然排在本轮最前)。
    """
    cur = str(state.get("cur") or "")
    fail = state.get("fail") or {}
    todo = [p for p in pl
            if str(p["sub"]).lower() > cur or str(p["sub"]).lower() in fail]
    todo.sort(key=lambda p: str(p["sub"]).lower())
    return todo


def sweep_advance(state: dict, sub: str, ok: bool,
                  retry_max: int = SWEEP_RETRY_MAX) -> dict:
    """推进游标 / 记失败 (**纯函数**, 便于单测)。

    · ok=True  → 游标单调前进到该 sub (执行是升序的, "到过"即"前缀已覆盖")
    · ok=False → 记一次失败, 未超上限则**不前进** (下轮重试该 sub);
      超上限则放弃**并前进** —— 否则一个永远失败的 sub 会让"本轮扫完"永远为假,
      又变成另一种静默饿死 (宁可记日志跳过, 也不能卡死整条接力)。
    """
    key = str(sub).lower()
    # dict(state) 保留 at/rounds/subs_last/new_last 等**观测字段** ——
    # 本函数只动 cur/fail (控制字段), 不能把观测字段吃掉。
    st = dict(state)
    st["cur"] = str(state.get("cur") or "")
    st["fail"] = dict(state.get("fail") or {})
    if ok:
        if key > st["cur"]:
            st["cur"] = key
        st["fail"].pop(key, None)
        return st
    n = int(st["fail"].get(key, 0)) + 1
    if n >= int(retry_max):
        st["fail"].pop(key, None)
        if key > st["cur"]:
            st["cur"] = key
    else:
        st["fail"][key] = n
    return st


def sweep_done(state: dict, plan_keys: list) -> bool:
    """本轮是否已扫完: 游标越过计划里最大的键, 且无待重试 (纯函数)。"""
    if state.get("fail"):
        return False
    if not plan_keys:
        return True
    return str(state.get("cur") or "") >= max(plan_keys)


def sweep_load(conn, key: str) -> dict:
    """读轮转游标 (读不到/脏数据 → 从头开始, 只会重扫不会漏)。"""
    try:
        # 刻意**不做 DDL**: pd_cursor 由 product_match/post_driven_match 建 (线上已有)。
        # 09-13 的 4.5 小时事故就是"带 IF NOT EXISTS 的 DDL 先拿锁后判存在" ——
        # 这里表不存在时直接降级 (从头扫), 不在取货热路径上建表。
        r = conn.execute("SELECT value FROM pd_cursor WHERE key=?", (key,)).fetchone()
        raw = r[0] if r else None
        if not raw:
            return sweep_state_new()
        d = json.loads(raw)
        if not isinstance(d, dict):
            return sweep_state_new()
        fail = d.get("fail") or {}
        return {"cur": str(d.get("cur") or ""),
                "fail": {str(k): int(v) for k, v in dict(fail).items()},
                "at": str(d.get("at") or ""),
                "rounds": int(d.get("rounds") or 0),
                "subs_last": int(d.get("subs_last") or 0),
                "new_last": int(d.get("new_last") or 0)}
    except Exception as e:  # noqa: BLE001 — 游标坏了不该拖垮取货
        print("[P] 轮转游标读取失败 (按从头开始): %s" % str(e)[:80], file=sys.stderr)
        return sweep_state_new()


def sweep_save(conn, key: str, state: dict) -> None:
    try:
        conn.execute("INSERT INTO pd_cursor (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(
                         {"cur": state.get("cur") or "",
                          "fail": state.get("fail") or {},
                          "at": state.get("at") or "",
                          "rounds": int(state.get("rounds") or 0),
                          "subs_last": int(state.get("subs_last") or 0),
                          "new_last": int(state.get("new_last") or 0)},
                         ensure_ascii=False)))
        conn.commit()
    except Exception as e:  # noqa: BLE001 — 写失败只影响效率 (下轮重扫)
        print("[P] 轮转游标写入失败: %s" % str(e)[:80], file=sys.stderr)


def _build_parser() -> argparse.ArgumentParser:
    """CLI 定义 (单独成函数 → 测试可以断言"没有 --cap-hot 这类第二套帽")。"""
    ap = argparse.ArgumentParser(description="P1 浅池达标 / P2 深池 (默认 dry-run)")
    ap.add_argument("--apply", action="store_true", help="真跑 (不加=只出计划)")
    ap.add_argument("--tier", default="all", choices=["all", "hot", "warm"])
    ap.add_argument("--limit", type=int, default=0, help="只处理计划里的前 N 个 sub")
    ap.add_argument("--comments", action="store_true",
                    help="只拉评论通道 (P2)")
    ap.add_argument("--both", action="store_true", help="帖 + 评论双通道 (P2)")
    ap.add_argument("--comment-cap", type=int, default=0,
                    help="评论目标条数覆盖 (0=按订户分档帽 300/1500/800, 与帖同一套; "
                         ">0 = 一次性覆盖 —— 会超过保留上限, 只在明确要深挖时用)")
    ap.add_argument("--days", type=int, default=90, help="取货窗口天数 (默认 90)")
    ap.add_argument("--max-requests", type=int, default=3000, help="本次运行请求上限")
    ap.add_argument("--max-req-per-sub", type=int, default=SUB_REQ_CAP)
    ap.add_argument("--min-interval", type=float, default=3.0,
                    help="按页塑形速率 (秒/请求, 默认 3.0 ≈ 1200 请求/小时)")
    ap.add_argument("--small-cap", type=int, default=DEFAULT_SMALL_CAP)
    ap.add_argument("--allow-concurrent", action="store_true",
                    help="C2 回填在跑时也强跑 (抢限流预算, 不建议)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--sweep-round", action="store_true",
                    help="轮转模式 (看守用): 按 sub 名升序分段扫, 游标存 pd_cursor; "
                         "扫完一遍打印 '[P] 本轮扫完' 并回绕。不加=旧行为 (不受游标影响)")
    return ap


def main() -> int:
    a = _build_parser().parse_args()

    do_comments = bool(a.comments or a.both)
    do_posts = not a.comments            # --comments = 只评论
    ccap = int(a.comment_cap or 0)   # 0 = 按订户分档帽 (与帖同一套; >0 = 一次性覆盖)

    # P1-2 守卫 (unified §7 ③ "两个轴必须同上"): **取货窗不许窄于目标量纲窗** ——
    # 目标用 90 天量纲却只取 7 天 = 缺口永不闭合 (每轮空转、入库 0)。这里按量纲窗抬齐,
    # 只会更宽: P1-3 ("非 deep 只补 7 天") 已撤回, 那是 policy 不是 bug 修复。
    days_eff = eff_days_for_dim(a.days)
    if days_eff != int(a.days):
        dim_days = days_eff
        print("[P] 取货窗 --days=%d < 目标量纲窗 %d 天 → 按 %d 天执行 "
              "(两轴必须同上, unified §7)" % (a.days, dim_days, days_eff), file=sys.stderr)

    # 轮转游标 (只在 --sweep-round 下参与)
    ckey = sweep_cursor_key(a.tier, do_posts, do_comments)
    cstate = sweep_state_new()
    conn = db_conn()
    try:
        db = conn.execute("SELECT current_database()").fetchone()[0]
        if "vibedollar" not in str(db):
            print(f"REFUSE: 目标库 {db!r} 不是 vibedollar 库", file=sys.stderr)
            return 2
        if a.sweep_round:
            cstate = sweep_load(conn, ckey)
        pl_all = plan(conn, small_cap=a.small_cap, tier=a.tier, limit=a.limit,
                      comments=do_comments, comment_cap=ccap,
                      days=days_eff)
    finally:
        conn.close()

    plan_keys = sorted(str(p["sub"]).lower() for p in pl_all)
    early_done = False
    pl = pl_all
    if a.sweep_round:
        pl = sweep_todo(pl_all, cstate)
        # 计划非空但游标已在末尾 → 上一轮已把这一遍扫完 (提前收尾, 不必空跑一轮)
        if pl_all and not pl:
            early_done = True

    tot_req = sum(p["requests_all"] for p in pl)
    by_tier = {2: 0, 1: 0, 0: 0}
    for p in pl:
        by_tier[p["tier"]] += 1
    summary = {"subs": len(pl), "plan_all": len(pl_all), "requests": tot_req,
               "dims_filled": 0,
               "posts_requests": sum(p["requests"] for p in pl),
               "comment_requests": sum(p["comment_requests"] for p in pl),
               "hot": by_tier[2], "warm": by_tier[1], "tail": by_tier[0],
               "posts": do_posts, "comments": do_comments,
               "eta_hours_at_1400rph": round(tot_req / 1400.0, 1),
               "apply": a.apply, "c2_running": _c2_running()}
    if a.json:
        print(json.dumps({"summary": summary, "top": pl[:25]},
                         ensure_ascii=False, indent=2))
    else:
        mode = ("帖+评" if (do_posts and do_comments) else
                ("仅评论" if do_comments else "仅帖"))
        _sweep = ""
        if a.sweep_round:
            _sweep = (f" [轮转: 计划共 {len(pl_all)}, 本轮 {len(pl)}, "
                      f"游标={cstate.get('cur') or '(起点)'}"
                      + (f", 待重试 {len(cstate.get('fail') or {})}"
                         if cstate.get("fail") else "") + "]")
        print(f"[P] 模式={mode} 待补 sub={len(pl)} 请求≈{tot_req} "
              f"(帖 {summary['posts_requests']} / 评 {summary['comment_requests']}; "
              f"hot={by_tier[2]} warm={by_tier[1]} tail={by_tier[0]}) "
              f"≈{summary['eta_hours_at_1400rph']}h @1400 请求/小时{_sweep}")
        for p in pl[:15]:
            _cname = "comments_90d" if p.get("dim_window") == 90 else "comments_7d"
            _cdim = (f"评{p['dim_window']}d={p.get(_cname, -1):>5} "
                     f"评目标={p['comment_target']:>5} ") if do_comments else ""
            print(f"   t{p['tier']} {p['sub'][:26]:<26} subs={p['subscribers']:>7} "
                  f"帖{p['dim_window']}d={p['posts_90d']:>6} 帖目标={p['target']:>5} "
                  f"现有={p['have']:>5} 缺={p['deficit']:>5}(req {p['requests']:>2}) "
                  + _cdim
                  + f"评论缺={p['comment_deficit']:>5}(req {p['comment_requests']:>2})"
                  + (f" [{p['comment_mode']} raw={p.get('comment_raw')}]"
                     if p.get("comment_mode") else ""))
        if not a.apply:
            print("   (dry-run: 不发请求/不写库; 确认后加 --apply)")

    if a.sweep_round and early_done:
        # 上一轮已把这一遍扫到末尾 (游标越界) → 本轮无事可做 = 该遍完成
        print("[P] 本轮扫完 — 计划内 sub 已全部扫过一遍 (游标在末尾)")
        if a.apply:
            try:
                _c = db_conn()
                try:
                    # 回绕: cur/fail 归零, 但保留 rounds/subs_last/new_last 等观测字段
                    _st = dict(cstate)
                    _st["cur"] = ""
                    _st["fail"] = {}
                    _st["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    sweep_save(_c, ckey, _st)
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001
                print("[P] 轮转游标回绕失败: %s" % str(e)[:80], file=sys.stderr)
        return 0
    if not a.apply:
        return 0
    if summary["c2_running"] and not a.allow_concurrent:
        print("REFUSE: C2 体量回填在跑 (同一份额度) —— 等它结束, "
              "或加 --allow-concurrent 强制 (不建议)", file=sys.stderr)
        return 3

    _sweep_conn = None

    def _save_sweep() -> None:
        """落盘轮转游标 (只在轮转模式; 失败只影响效率 —— 下轮重扫同一段)。

        2026-09-16 (owner: "做" —— 断点续扫): **每完成一个 sub 就落一次盘**, 不再是每轮一次。
          原来只在整轮末落盘 → 中途重启接力会丢掉**整整一轮**的进度 (P2 一轮 ≈ 60 分钟,
          实测第一轮 13:57→15:00); 现在最多重做 1 个 sub (upsert 幂等, 重做无害)。
          代价刻意压到最低: 单行 UPDATE 打在 pd_cursor (KV 小表), 且**整轮复用一个连接**
          (原实现每次 db_conn() 重连) —— 于是 P1 (78 sub / 10 分钟一轮) 也只是 78 次极轻写入。

        ⚠️ 语义随之变化 (巡检读它): at = **上次有 sub 完成的时刻** (不再是"上一轮结束时刻")
          → 巡检据此判"多久没有任何推进"; rounds/subs_last/new_last **仍只在整轮结束时**
          更新, 语义保持"已完成遍数 / 上一轮的最终值"。
        """
        nonlocal _sweep_conn
        if not a.sweep_round:
            return
        try:
            if _sweep_conn is None:
                _sweep_conn = db_conn()
            sweep_save(_sweep_conn, ckey, cstate)
        except Exception as e:  # noqa: BLE001
            print("[P] 轮转游标保存失败: %s" % str(e)[:80], file=sys.stderr)

    def _close_sweep() -> None:
        """释放复用连接 (进程退出本会回收, 这里显式收尾)。"""
        nonlocal _sweep_conn
        if _sweep_conn is not None:
            try:
                _sweep_conn.close()
            except Exception:  # noqa: BLE001
                pass
            _sweep_conn = None

    # ── 执行 ──
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as ASP
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    used = 0
    done = 0
    new_total = 0          # 本轮**入库总条数** (观测: 巡检看"取货在跑但零入库"那种空转)
    dims_filled = 0        # 本轮顺手补上的**评论量纲**行数 (B1 观测: 少了它就看不出回写有没有生效)
    gap_skipped = 0        # B2-a 观测: "整窗已覆盖"的缺口被跳过的次数 (省下的就是原来白烧的请求)
    _now = int(time.time())
    # ── A3-b (2026-09-17, owner "继续"): **跨 sub 预取** ──────────────────────
    # 为什么: 本脚本的翻页是"下一页游标依赖上一页"(**_roll 内部天然串行**, 实测某 sub 15 页
    #   = 15 秒), 所以并发只能**跨 sub** —— 处理第 k 个 sub 的同时, 后台已经在拉第 k+1 个的
    #   两条通道 (posts/comments 彼此独立)。只重叠 HTTP; upsert/回写量纲/游标/预算都在主线程。
    #   受 provider 的 ARCTIC_MAX_INFLIGHT 管辖: 默认 1 → _ex=None → **逐字节退回串行** (零回归)。
    #   ⚠️ 预取用的 cap 取"本 sub 最多可能用到的行数"(_per_sub*PAGE): 结果只会比主循环需要的不多不少
    #      地多取一些**真实缺口**行 (B2-a 之后没有重复行), 页数照实计进 used, 预算仍然诚实。
    _inh = 1
    try:
        _inh = arctic_max_inflight()
    except Exception:  # noqa: BLE001
        pass
    _ex = None
    _pf: dict = {}
    if _inh > 1:
        from concurrent.futures import ThreadPoolExecutor
        _ex = ThreadPoolExecutor(max_workers=max(1, min(2, _inh)))

    def _prefetch(k: int) -> None:
        """把第 k 个 sub (0-based) 的两条通道**预发**出去 (只做 HTTP)。"""
        if _ex is None or k < 0 or k >= len(pl) or k in _pf:
            return
        _p = pl[k]
        _specs = []
        if do_posts and int(_p.get("deficit") or 0) > 0:
            _w0 = fetch_window(int(_p.get("post_oldest") or 0), _now, days_eff)
            if _w0["mode"] != "covered":
                _specs.append(("posts", _w0, min(int(_p["deficit"]),
                                                a.max_req_per_sub * PAGE)))
        if do_comments and int(_p.get("comment_raw") or 0) > 0 \
                and _p.get("comment_mode") != "depth":
            _c0 = fetch_window(int(_p.get("comment_oldest") or 0), _now, days_eff)
            if _c0["mode"] != "covered":
                _rawc = (min(int(_p.get("comment_raw") or 0),
                             int(_p.get("comment_deficit") or 0))
                         if _c0["mode"] == "older" else int(_p.get("comment_raw") or 0))
                if _rawc > 0:
                    _specs.append(("comments", _c0,
                                   min(_rawc, a.max_req_per_sub * PAGE)))
        if not _specs:
            return
        _pf[k] = {}
        for _kind, _w0, _cap0 in _specs:
            _fn = (prov.fetch_subreddit_posts_roll if _kind == "posts"
                   else prov.fetch_subreddit_comments_roll)
            _pf[k][_kind] = _ex.submit(_fn, _p["sub"], days=_w0["days"],
                                       cap=_cap0, before=_w0["before"])

    _prefetch(0)
    for _idx, p in enumerate(pl):
        if used >= a.max_requests:
            break
        sub_failed = False
        sub_new = 0
        _prefetch(_idx + 1)          # 先把下一个 sub 的请求发出去 (在途 <=2)
        for kind in (["posts"] if do_posts else []) + \
                (["comments"] if do_comments else []):
            if used >= a.max_requests:
                break
            defi = p["deficit"] if kind == "posts" else p["comment_deficit"]
            need = p["requests"] if kind == "posts" else p["comment_requests"]
            if kind == "posts":
                raw = p["deficit"]
            else:
                raw = int(p.get("comment_raw") or p.get("comment_deficit") or 0)
            if raw <= 0:
                continue
            # B2-a (2026-09-17, owner "开始"): 只拉"更老那段缺口" (before = 自己已存的最老时间);
            #   整窗已覆盖 → **跳过** —— 缺口是"供给不足"(C2 外推高估), 再拉只会 100% 重复。
            #   必须放在算 budget **之前**: 老代码把"缺口"算成"翻过已存前缀的行数"
            #   (评论 c_raw = have + 缺口 → 实测 have=2953/缺 47 却要 31 页), 页数就是白烧的请求。
            #   deep 评论的"深度口径"要覆盖整窗, 不走这条 (它的退役是 P2-2)。
            _is_deep_c = (kind == "comments" and p.get("comment_mode") == "depth")
            _oldest = (int(p.get("post_oldest") or 0) if kind == "posts"
                       else int(p.get("comment_oldest") or 0))
            if _is_deep_c:
                _w = {"mode": "newest", "before": None, "days": days_eff}
            else:
                _w = fetch_window(_oldest, _now, days_eff)
            if _w["mode"] == "covered":
                gap_skipped += 1
                continue
            if kind == "comments" and _w["mode"] == "older":
                # 有 before 之后只需缺口那么多行 —— "翻过前缀"是没有 before 时的将就做法
                raw = min(raw, max(0, int(p.get("comment_deficit") or 0)))
                need = max(1, -(-raw // PAGE)) if raw else 0
            # 深池评论按原始行翻页 → 每 sub 请求上限用 DEEP_COMMENT_PAGES
            # (原用 max_req_per_sub 会把深挖切成 3 页, 永远翻不过已存前缀)
            _per_sub = (DEEP_COMMENT_PAGES if p.get("comment_mode") == "depth"
                        else a.max_req_per_sub)
            budget = min(_per_sub, need, a.max_requests - used)
            if budget <= 0:
                continue
            t0 = time.time()
            # A3-b: 这一通道若已被预取, 直接取结果 (请求早已在飞); 否则同步抓。
            _fu = (_pf.get(_idx) or {}).pop(kind, None)
            try:
                if kind == "posts":
                    if _fu is not None:
                        r = _fu.result()
                    else:
                        r = prov.fetch_subreddit_posts_roll(p["sub"], days=_w["days"],
                                                            cap=min(raw, budget * PAGE),
                                                            before=_w["before"], split=True)
                    n_new = post_store.upsert_posts(r.get("posts") or [])
                    # B1 (2026-09-17, owner 同意吞吐稿 §4-B1): 顺手把**评论量纲**补上。
                    #   同一份回包本就带 num_comments → 用 estimate_dimensions 的同一套公式
                    #   算 comments_7d/90d 写回目录 (post_store 侧**只填 -1, 不覆盖**)。
                    #   这样 P0-3 那 5.98 万行"只为拿一个数字"的重测请求会自然变少。
                    #   ⚠️ 两道闸 (2026-09-17 实测踩到第一道才补第二道):
                    #      ① 样本 < COMMENT_DIM_MIN_SAMPLE 行 → 跳过 (1-2 帖外推 ×180, 比 -1 更糟);
                    #      ② **只写"窗口已覆盖"的样本** (covered_90d) —— 截断样本的外推值会失真:
                    #         实测 r/movies (34M 订户) 最新 100 帖的 num_comments 全是 0 →
                    #         comments_90d 被算成 0 → P1-2 的评论目标变 0 → **该 sub 的评论再也不拉**;
                    #         未覆盖窗口 = 外推, 宁可不写 (等 C2 或下次覆盖窗口的取货来填)。
                    try:
                        _rows = r.get("posts") or []
                        if len(_rows) >= COMMENT_DIM_MIN_SAMPLE:
                            _dims = estimate_dimensions(_rows, days_eff, int(time.time()))
                            if _dims.get("covered_90d"):
                                if post_store.catalog_fill_comment_dims(
                                        p["sub"], _dims["comments_7d"], _dims["comments_90d"]):
                                    dims_filled += 1     # 观测: 本轮真的补了几行
                    except Exception:  # noqa: BLE001 — 补量纲失败绝不影响取货
                        pass
                else:
                    if _fu is not None:
                        r = _fu.result()
                    else:
                        r = prov.fetch_subreddit_comments_roll(p["sub"], days=_w["days"],
                                                               cap=min(raw, budget * PAGE),
                                                               before=_w["before"], split=True)
                    n_new = post_store.upsert_comments(r.get("comments") or [])
                # 2026-09-15 修 (P1 帖子通道从未成功过):
                #   provider 契约是 `{"posts": [...], "raw": len(raw)}` —— **`raw 是 int(条数)`**
                #   (arctic_shift_provider.py:273 / :312)。原代码 `len(r.get("raw") or [])`
                #   对 int 取 len **必抛 TypeError** → [posts] 通道 **✗3,319 / ✓1**、主日志 0 条成功行;
                #   更糟的是异常发生在 `used += pages` 与节流 `sleep` **之前** → 被跳过:
                #     · `--max-requests` 预算永不生效 → 一轮跑完全部 16,383 个 sub(≈50.8h)、
                #       `run_until_done` 的 400 轮上限形同虚设 → **P2 实际不可达**;
                #     · `--min-interval` 塑形失效 → 与 C2/C6 **无协调**地抢上游额度;
                #     · 成功日志一行都不出 → 外面完全看不见。
                #   两条通道统一按契约取 int(原始条数) —— `raw` 本身就是 len, 不能再套 len。
                n_raw = int(r.get("raw") or 0)
            except Exception as e:  # noqa: BLE001
                print(f"   ✗ {p['sub']} [{kind}]: {str(e)[:70]}")
                if getattr(ASP, "_RATE_LIMITED", 0):
                    print("[P] 撞 429 → 停批 (重跑自动续)")
                    _save_sweep()
                    _close_sweep()
                    return 3
                sub_failed = True
                continue
            if getattr(ASP, "_RATE_LIMITED", 0):
                print("[P] 撞 429 → 停批 (重跑自动续)")
                _save_sweep()
                _close_sweep()
                return 3
            pages = max(1, (n_raw + PAGE - 1) // PAGE)
            used += pages
            sub_new += int(n_new or 0)
            print(f"   ✓ {p['sub'][:26]:<26} [{kind}] 拉 {n_raw} 入库 {n_new} "
                  f"页≈{pages} 累计请求≈{used}")
            wait = pages * a.min_interval - (time.time() - t0)
            if wait > 0:
                time.sleep(wait)
        _pf.pop(_idx, None)          # A3-b: 该 sub 的预取槽用完即丢
        done += 1
        new_total += sub_new
        if a.sweep_round:
            # 该 sub 本轮处理完毕 (成功 / 无需取货) → 游标前进;
            # 任一通道抛非 429 异常 → 记失败 (不前进, 下轮重试)
            cstate = sweep_advance(cstate, p["sub"], not sub_failed)
            # 断点续扫: 每完成一个 sub 落一次盘 (at 随之刷新 = "上次推进时刻")
            cstate["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _save_sweep()
    if _ex is not None:
        _ex.shutdown(wait=False)   # A3-b: 收尾 (别让残留抓取线程拖住进程)
    summary["dims_filled"] = dims_filled
    summary["gap_skipped"] = gap_skipped
    print(f"[P] 完成 sub={done} 请求≈{used} (上限 {a.max_requests}); "
          f"重跑可继续 (缺口即游标); 顺手补评论量纲 {dims_filled} 行"
          + (f"; 跳过 {gap_skipped} 个\"整窗已覆盖\"的缺口 (B2-a 省下的请求)" if gap_skipped else ""))
    if a.sweep_round:
        _finished = sweep_done(cstate, plan_keys)
        _rounds = int(cstate.get("rounds") or 0)
        if _finished:
            print("[P] 本轮扫完 — 计划内 sub 已全部扫过一遍 (判据=游标越界, 非缺口=0)")
            _rounds += 1
            cstate = sweep_state_new()      # 回绕: cur/fail 归零 (rounds 下面补回)
        # 观测字段 (巡检 §11 读): 推进铁证 = rounds 单调递增; 入库量 = new_last
        cstate["rounds"] = _rounds
        cstate["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        cstate["subs_last"] = done
        cstate["new_last"] = new_total
        if _finished:
            print(f"[P] 本轮入库 {new_total} 条, 累计完成 {_rounds} 遍 (B1 补量纲 {dims_filled})")
        else:
            print(f"[P] 轮转游标推进到 {cstate.get('cur') or '(起点)'} "
                  f"(待重试 {len(cstate.get('fail') or {})}; 本轮入库 {new_total}; "
                  f"补量纲 {dims_filled}) — 下轮续扫")
        _save_sweep()
    _close_sweep()
    return 0


if __name__ == "__main__":
    sys.exit(main())
