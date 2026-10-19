#!/usr/bin/env python3
"""V3 post_store 仓库层 (M1, 2026-08-19 V3 方案 §3.4/§十一)。

拉取入库 + 本地匹配解耦:
- products 实体 (M1 前置: M3 词体系依赖 product_id FK)
- post_store 全量帖库 (90 天滚动窗口, post_id 幂等去重)
- post_store_fts FTS5 全文索引 (V3 v3.2: M4 即做, 高频匹配路径)
- 锚点拉取 → INSERT OR IGNORE 入库 (自适应重复拉取不浪费)

与 v2 生产 (sub_backend/mcp_server) 同库 (VIBEDOLLAR_DB), 独立表互不干扰。
"""
import os
from vibedollar_v2.pipeline.db import db_conn, is_pg
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import html
import re
import sqlite3
import time
from pathlib import Path

# 生产: VIBEDOLLAR_DB 环境变量覆盖 (与 mcp_server/sub_backend 共用 mcp_store.db)
ROOT = Path(__file__).parent.parent.parent  # vibedollar_v2/ 的上级 = 仓库根

POST_WINDOW_DAYS = 90  # 90 天滚动窗口 (V3 §3.4)
SHALLOW_WINDOW_DAYS = 30  # 2026-09-16 (owner 决策 P0-4): 7 → **30** —— 与候选寿命对齐。
                          # 依据: lead_pool 未领候选里 **7–30 天的有 66,994 条 (71%)**, 而 C5 设计是
                          # "未领候选不存正文, **领取时**才从语料附着" → 语料只留 7 天 = 这批候选
                          # 领取时取不到正文 (实测 delivered_log 已 404/868 = 46% 缺正文)。
                          # ⚠️ 连带 (自动继承本常量, 无需另改): tick 冷启动窗 sub_pull.py:883。
                          # (原还有"新 sub 发现窗 sub_discovery.py:213" —— 该模块 2026-09-21 已删。)
# ── 保留上限 = 该 sub 的**取货/目标帽** (硬约束①: 保留上限 ≥ 拉取帽, 否则"拉了又删") ──
# 口径与 scripts/shallow_pool_sweep._target() 完全对齐 (该函数已改为引用下面这些常量;
# 值由 tests/test_retention_ceiling.py 交叉断言守着 —— 别只改一边)。
SHALLOW_KEEP_TOP = 300   # <20k 订阅 (含 sub_catalog 里查不到的 sub) 的保留上限 = 其拉取帽。
SUB_CAP_20K = 1500       # 20k–100k 订阅的保留上限 = 其拉取帽 (`_target`: 1500)
SUB_CAP_100K = 800       # >=100k 订阅的保留上限 = 其拉取帽 (`_target`: 800)
SUB_BAND_20K = 20_000    # 分档阈值 (与 _target 同源)
SUB_BAND_100K = 100_000
# 评论**不再有独立帽** (2026-09-16 owner: "一直强调对齐 post 机制, 你还是搞两套机制"):
#   帖与评论共用上面三个分档帽 (sub_catalog.subscribers 分档) —— 目标侧见
#   shallow_pool_sweep._band_cap/_comment_target, 保留侧见 cleanup_comments(per_sub_cap)。
#   评论目前**还没有量纲** (comments_90d, P0-3 未做) → 目标是纯帽 (条数口径);
#   P0-3/P1-2 落地后只把目标改成 min(comments_90d, 同一个帽), 帽本身不再动。
DEEP_KEEP_TOP = 30000    # 2026-09-16 (owner 决策 P0-4): deep 每 sub **保留上限**。
                         # 实测 deep 90 天量最大 **25,766 < 30,000** → 该上限不生效, 真正生效的是
                         # 90 天窗 = deep 现状不变 (178,668 行)。
                         # 旧口径 = max(7d 窗口, 最近 3000 条) (保底/下限): 实测 34,929 个非 deep sub
                         # 的 7 天帖量中位数只有 5 条 (仅 3 个 ≥3000) → max 恒等于 3000 → 7 天窗
                         # 从未生效, 保留规则事实上不删 (只删 1,214 行 / 6.31M = 0.019%)。
                         # 2026-09-16 (owner 决策, 方案 A): 改成**上限** + 上限按档位对齐拉取帽。
BULK_PULL_CAP = 3000     # **取货队列** roll 的每 sub 原始行上限 (浅试货 7d / deep 深补 90d 同用)。
                         # 2026-09-16 拆出来: 原先直接复用 SHALLOW_KEEP_TOP —— 那个常量改成 300 后
                         # 会把"deep 深补拉 90 天历史"也压到 300 条 (deep 的意义就是补历史) →
                         # 独立成常量并**保持 3000 不变** (sub_pull.run_bulk_pull_once 使用)。
BODY_TRUNCATE = 40000   # body 截断 (Reddit selftext 官方上限 40000 — 完整保存)


# ── 该 sub 的**保留窗天数** (单一真源: 清理腿 + C2 写入过滤共用同一函数) ────────
# 2026-09-19 (owner 批"改"): C2 体量回填每 sub 发 **1 次请求** (days=90, limit<=100),
#   回包**原样入库** —— 而非 deep 的保留窗只有 30 天 → 30–90 天的行"写进来就注定
#   被次日清理删掉" (实测: 待删行 88.6% 入库 <24h, 窗口腿占删除量 91%, ≈23 万行/天 churn)。
#   修法: **请求不变** (量纲 posts_90d 必须要 90 天样本), 只在 upsert_posts **之前**
#   按该 sub 的保留窗过滤 (见 scripts/backfill_sub_catalog.filter_by_retention)。
# ⚠️ 窗口定义**只能有这一处**: 清理腿 (cleanup_expired / cleanup_comments) 与写入过滤
#   (backfill_sub_catalog) 都必须调 retention_window_days —— 两边各写一份 =
#   口径漂移 = "写了又被删 / 该删没删"。tests/test_write_retention_window.py 用
#   **AST 静态守卫**断言两处都调它, 且别处不许再手写这套三元式。
DEEP_TIER = "deep"


def _tier_of(sub_row) -> str:
    """从 sub_reserve 的行 / tier 字符串 / None 里取 tier (小写; 取不到 → '')。"""
    if sub_row is None:
        return ""
    if isinstance(sub_row, str):
        return sub_row.strip().lower()
    try:
        v = sub_row["tier"]                 # dict / PG 行 (_R) / sqlite3.Row
    except Exception:  # noqa: BLE001
        v = getattr(sub_row, "tier", "")
    return str(v or "").strip().lower()


def retention_window_days(sub_row) -> int:
    """**该 sub 的保留窗天数** —— 单一真源 (清理腿与 C2 写入过滤共用同一函数)。

    sub_row: sub_reserve 的行 (dict / PG 行) / tier 字符串 / None。
      · deep (tier='deep') → POST_WINDOW_DAYS (90 天)
      · 其余 (含无记录)    → SHALLOW_WINDOW_DAYS (30 天) ← 与清理的缺省同口径

    ⚠️ 任何地方都不许再手写 `POST_WINDOW_DAYS if tier=='deep' else SHALLOW_WINDOW_DAYS`
      —— 那正是"两边口径漂移"的写法 (静态守卫会红)。
    """
    return POST_WINDOW_DAYS if _tier_of(sub_row) == DEEP_TIER else SHALLOW_WINDOW_DAYS


def deep_subs(conn=None) -> set:
    """sub_reserve 里 tier='deep' 的 sub 名 (**小写**集合) —— deep 判定的单一真源。

    批量场景 (C2 一批 1000 个 sub) 预取一次即可 —— 与 cleanup_expired 的
    `LOWER(sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')` 同口径。
    读不到 (表未建/无权限) → 空集 = 全按浅档 (与 cleanup 的缺省、sub_pull 的 except 同口径),
    **不抛** —— 写入侧不该因为一个 tier 读失败就整批停摆。
    """
    c = conn if conn is not None else _conn()
    try:
        rows = c.execute("SELECT LOWER(sub) FROM sub_reserve WHERE tier=?",
                         (DEEP_TIER,)).fetchall()
        out = set()
        for r in rows:
            v = str(_one(r) or "").strip().lower()
            if v:
                out.add(v)
        return out
    except Exception:  # noqa: BLE001
        return set()
    finally:
        if conn is None:
            c.close()


def retention_window_days_for_sub(sub: str, deep_set=None, conn=None) -> int:
    """按 **sub 名**取保留窗天数 —— C2 写入过滤的入口 (tier 判定与大小写口径也在这)。

    deep_set 可由 deep_subs() 预取 (省连接); 不给则现查 sub_reserve。
    最终天数**一律**由 retention_window_days 决定 (单一真源, 不在这里写第二套规则)。
    """
    s = str(sub or "").strip().lower()
    if deep_set is None:
        deep_set = deep_subs(conn=conn)
    return retention_window_days(DEEP_TIER if s in deep_set else "shallow")


# ── 评论时间基准 (P2, 2026-09-18 owner 已同意) ────────────────────────────────
# 问题: `comment_store.created_utc` 有 **33,270/504,501 = 6.6%** 是 0 ——
#   upsert_comments 落库该列是 2026-09-13 才加的, 之前入库的行时间**从未写过**。
#   凡按"评论时间"做**窗口/分档/覆盖**判定的读路径, 0 都会把判定算错:
#   最典型的是 shallow_pool_sweep.plan 的 oldest_utc (旧写法 MIN(created_utc)
#   + WHERE created_utc>0): 一个 sub 只要**全部**评论都是 0, 就被判成"从未覆盖"
#   → 每轮都重翻 40 页深挖 (实测而 deep 口径正是靠它决定要不要再拉)。
# 口径 (单一事实源, 只此一处): 未知时间用 **fetched_at** 兜底 ——
#   fetched_at 是我们**必然写入**的到达时刻, 只会**晚于**真实 created_utc,
#   不会让它更早 → 是保守下界 (判定"覆盖到某时刻"时宁可少算, 不会假绿)。
# ⚠️ 任何读 comment_store.created_utc 的 SQL **必须**用本表达式, 不许各处手写
#   (口径漂移 = 判定漂移); tests/test_comment_ts_fallback.py 用 AST 静态守着。
# 类型: created_utc BIGINT(epoch 秒) vs fetched_at TEXT 'YYYY-MM-DD HH:MM:SS'
#   → PG 必须先把 fetched_at 转 epoch 再 COALESCE (否则 bigint/text 类型不匹配)。
def comment_ts_expr(alias: str = "", conn=None) -> str:
    """评论时间基准 SQL 片段: COALESCE(NULLIF(created_utc,0), epoch(fetched_at))。

    alias 给表别名时加前缀 (如 "cm" → "cm.created_utc"); 空 = 裸列名
    (用于 `FROM comment_store` 无别名的语句)。
    conn 给"要跑这条 SQL 的连接" → 按**连接**判方言 (生产恒 PG; sqlite 仅测试,
    但 tests 里 plan() 是拿真 sqlite 连接跑的, 所以不能只看全局 is_pg())。
    """
    _a = (str(alias) + ".") if alias else ""
    _pg = is_pg() if conn is None else not isinstance(conn, sqlite3.Connection)
    if _pg:
        return ("COALESCE(NULLIF(%screated_utc,0), "
                "CAST(EXTRACT(EPOCH FROM NULLIF(%sfetched_at,'')::timestamp) AS BIGINT))"
                % (_a, _a))
    return ("COALESCE(NULLIF(%screated_utc,0), "
            "CAST(strftime('%%s',%sfetched_at) AS INTEGER))" % (_a, _a))


_PG_SCHEMA_DONE = False  # R32: PG DDL 一次性标记 (热路径免 DDL 锁)

# 2026-09-13 生产事故修复 (post_store 4.2h 清理 DELETE 占表锁):
# 现象 — `cleanup_expired` 的大 DELETE 在 post_store 上跑了 4 小时, 期间
# `CREATE INDEX IF NOT EXISTS idx_post_sub_utc` 等锁 4h, 4 个新进程的
# `ALTER TABLE post_store ADD COLUMN IF NOT EXISTS pid` 各等锁 2~22 分钟 →
# **每个新起的管线进程都卡在 init_tables**, 探针脚本全部超时。
# 根因 — PG 的 `CREATE INDEX IF NOT EXISTS` / `ALTER ... IF NOT EXISTS`
# **先拿表锁再判断对象是否存在** (对象已存在也照样等锁), 而 post_store.py
# 里两条 CREATE INDEX 当时在 `_PG_SCHEMA_DONE` 守卫**之外** → 每次
# `_conn()` (每请求) 都执行一次。
# 修法 — PG 的列/索引 DDL 全部收进 `_pg_ensure_schema`: 每项**先查
# catalog (纯 SELECT, 不拿表锁)**, 只在确实缺失时才发 DDL, 且 DDL 前设
# `lock_timeout=3s` — 拿不到锁就跳过并告警, **绝不再让进程启动/请求路径
# 无限等锁** (缺列会在业务查询处明确报错, 比静默卡死可诊断得多)。
_PG_LOCK_TIMEOUT = "3s"  # DDL 锁等待上限 (PG 语法: '3s'/'3000ms')


def _pg_column_exists(c, table: str, column: str) -> bool:
    """PG 列存在性 (information_schema 纯 SELECT — 不拿表锁)。"""
    try:
        row = c.execute("SELECT 1 FROM information_schema.columns "
                        "WHERE table_name=? AND column_name=?", (table, column)).fetchone()
        return bool(row)
    except Exception as e:  # catalog 查不动 → 当作缺失 (走带超时的 DDL 尝试)
        print(f"[post_store.init] 列存在性检查失败 ({table}.{column}): {e!r}", flush=True)
        return False


def _pg_table_exists(c, table: str) -> bool:
    """PG 表存在性 (information_schema 纯 SELECT — 不拿表锁)。"""
    try:
        row = c.execute("SELECT 1 FROM information_schema.tables "
                        "WHERE table_name=?", (table,)).fetchone()
        return bool(row)
    except Exception as e:  # noqa: BLE001
        print(f"[post_store.init] 表存在性检查失败 ({table}): {e!r}", flush=True)
        return False


def _pg_index_exists(c, index: str) -> bool:
    """PG 索引存在性 (pg_indexes 纯 SELECT — 不拿表锁)。"""
    try:
        row = c.execute("SELECT 1 FROM pg_indexes WHERE indexname=?", (index,)).fetchone()
        return bool(row)
    except Exception as e:
        print(f"[post_store.init] 索引存在性检查失败 ({index}): {e!r}", flush=True)
        return False


def _pg_try_ddl(c, sql: str, label: str) -> bool:
    """执行一条 PG DDL — 锁等待上限 3s; 失败只告警不抛 (启动路径永不卡死)。

    返回 True = 成功 (或对象本就存在, 由调用方先判); False = 未完成, 下次再试。
    """
    try:
        c.commit()  # 先把前置建表落盘 — 失败回滚只影响本次 DDL
        c.execute(f"SET lock_timeout = '{_PG_LOCK_TIMEOUT}'")
        c.execute(sql)
        c.execute("RESET lock_timeout")
        c.commit()
        return True
    except Exception as e:
        try:
            c.rollback()  # 清 aborted 事务 + 回滚 SET lock_timeout (会话恢复默认)
        except Exception:
            pass
        print(f"[post_store.init] DDL 跳过 ({label}, 锁等待超 {_PG_LOCK_TIMEOUT}): {e!r}",
              flush=True)
        return False


# ── sub_catalog rules 分析列: **可复用的安全入口** (2026-09-18 P0) ─────────────
# 为什么单独抽一个公开函数: 阶段6 的三条腿用**三套连接工厂** ——
#   · vibedollar_v2/pipeline/sub_rules.py  → post_store._conn()  (走本文件的 _pg_ensure_schema)
#   · scripts/merge_sub_rules.py            → metrics._conn()     (**不走**本文件)
#   · scripts/fetch_sub_rules.py            → metrics._conn()
#   · scripts/backfill_rules_raw_hash.py    → metrics._conn()
# 把补列只挂在 _pg_ensure_schema 上, 后面那几条连接**永远见不到新列** → 第一次查
# analyzed_raw_hash 就炸 (column does not exist), 而不是"自动补上" —— 那正是本仓库
# 反复踩过的"改了代码线上没那列"的静默漂移。所以补列动作抽成任何连接都能调的入口。
# 判据/手法与 _pg_ensure_schema 内**同源** (先查 information_schema 纯 SELECT, 缺了才发
# 限时 DDL —— 见 _pg_column_exists / _pg_try_ddl 的事故注释), 不另写一套裸 ALTER。
SUB_CATALOG_RULES_COLUMNS = (
    # 2026-09-18 P0 (owner 已同意): raw 文本指纹 —— 把"这行 raw 有没有被分析/结构化消费过"
    #   从时间戳判据换成**内容判据**。写侧 = sub_rules.analyze_all (分析腿) 与
    #   merge_sub_rules.main (合并腿); 算指纹的唯一函数 = sub_rules_map.raw_fingerprint。
    ("analyzed_raw_hash", "TEXT"),
)


def ensure_rules_columns(c, columns=SUB_CATALOG_RULES_COLUMNS) -> bool:
    """保证 sub_catalog 的 rules 分析列存在 (幂等; **任何连接**都可调)。True = 全就绪。

    与 _pg_ensure_schema 的区别只是"给哪条连接用" —— 判据与 DDL 手法完全同源:
    先查 information_schema (纯 SELECT, 不拿表锁), 只有确实缺列才发限时 DDL。
    """
    ok = True
    for _col, _ddl in columns:
        if not _pg_column_exists(c, "sub_catalog", _col):
            ok &= _pg_try_ddl(c, "ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS "
                                 f"{_col} {_ddl}", f"sub_catalog.{_col}")
    return ok


def _pg_ensure_schema(c) -> bool:
    """保证 PG 侧 post_store/comment_store 的列与索引就绪 (存在性检查 + 限时 DDL)。

    (未在文件顶部 — 与 _PG_SCHEMA_DONE 同域, 便于一处读懂来龙去脉)
    返回 True = 全部就绪; False = 有对象没建成 (下次 init 再试)。
    """
    ok = True
    # post_store: pid (帖驱动水位) / tsv 生成列 + GIN (帖驱动匹配核心) / sub 窗口索引
    if not _pg_column_exists(c, "post_store", "pid"):
        ok &= _pg_try_ddl(c, "ALTER TABLE post_store ADD COLUMN IF NOT EXISTS pid BIGSERIAL",
                          "post_store.pid")
    if not _pg_column_exists(c, "post_store", "tsv"):
        ok &= _pg_try_ddl(c, """ALTER TABLE post_store ADD COLUMN IF NOT EXISTS tsv tsvector
            GENERATED ALWAYS AS (to_tsvector('english',
            coalesce(title,'') || ' ' || coalesce(body,''))) STORED""", "post_store.tsv")
    if not _pg_index_exists(c, "idx_post_tsv_gin"):
        ok &= _pg_try_ddl(c, "CREATE INDEX IF NOT EXISTS idx_post_tsv_gin "
                             "ON post_store USING GIN(tsv)", "idx_post_tsv_gin")
    if not _pg_index_exists(c, "idx_post_sub_utc"):
        ok &= _pg_try_ddl(c, "CREATE INDEX IF NOT EXISTS idx_post_sub_utc "
                             "ON post_store(sub, created_utc)", "idx_post_sub_utc")
    # comment_store: tsv 生成列 + GIN (评论匹配核心) / post_id 回查索引
    if not _pg_column_exists(c, "comment_store", "tsv"):
        ok &= _pg_try_ddl(c, """ALTER TABLE comment_store ADD COLUMN IF NOT EXISTS tsv tsvector
            GENERATED ALWAYS AS (to_tsvector('english',
            coalesce(body, ''))) STORED""", "comment_store.tsv")
    if not _pg_index_exists(c, "idx_comment_tsv_gin"):
        ok &= _pg_try_ddl(c, "CREATE INDEX IF NOT EXISTS idx_comment_tsv_gin "
                             "ON comment_store USING GIN(tsv)", "idx_comment_tsv_gin")
    if not _pg_index_exists(c, "idx_comment_post_id"):
        ok &= _pg_try_ddl(c, "CREATE INDEX IF NOT EXISTS idx_comment_post_id "
                             "ON comment_store(post_id)", "idx_comment_post_id")
    # comment_store.created_utc — 2026-09-13 (P2 深度口径): 评论真实时间。
    # provider 一直返回 created_utc, 但 upsert_comments 从未落库 → 无法判断
    # "这个 sub 的评论覆盖到多久以前" → P2 只能用条数口径 (会把已存前缀当缺口,
    # 反复拉重复行)。存量行 created_utc=0 = 未知 (会被深度口径视为"未覆盖"→ 重拉一次)。
    if not _pg_column_exists(c, "comment_store", "created_utc"):
        ok &= _pg_try_ddl(c, "ALTER TABLE comment_store ADD COLUMN IF NOT EXISTS "
                             "created_utc BIGINT DEFAULT 0", "comment_store.created_utc")
    # 2026-09-14 (触达助手 P1, §13.5): 补两处历史缺列。档案**本来就返回**这两个
    # 字段 → 同一请求零额外成本; 缺了则"顶层评论 vs 回复评论"无法区分(做不了
    # "谁回了谁"), flair 使用率也只能每次回捞。加列 nullable/无 default → 只改元数据。
    if not _pg_column_exists(c, "comment_store", "parent_id"):
        ok &= _pg_try_ddl(c, "ALTER TABLE comment_store ADD COLUMN IF NOT EXISTS "
                             "parent_id TEXT", "comment_store.parent_id")
    if not _pg_column_exists(c, "post_store", "flair"):
        ok &= _pg_try_ddl(c, "ALTER TABLE post_store ADD COLUMN IF NOT EXISTS "
                             "flair TEXT", "post_store.flair")
    # ── sub_catalog: 规则载体 + 结构化分析列 (2026-09-14 owner: "对所有 sub 的 rules
    #    先进行修复, 然后结构化分析, 例如账号注册时长、Karma 要求等") ──
    # 为什么现在才加: 枚举接口**本来就返回** submit_text / description / 两个门槛布尔
    # (实测 limit=100 时 submit_text 非空 69/100、description 98/100, 见
    #  docs/sub-catalog-rules-backfill-plan-20260914.md §1) —— 零额外请求白拿,
    # 之前只是**没映射、没落列**。
    # 三态纪律: 门槛/数值列 **NULL = 接口没给或文本未提及**, 绝不写 0 冒充"无要求"。
    for _col, _ddl in (
            ("submit_text", "TEXT DEFAULT ''"),
            ("description", "TEXT DEFAULT ''"),
            ("rules_source", "TEXT DEFAULT ''"),        # submit_text | public_description | ''
            ("rules_fetched_at", "TIMESTAMPTZ"),
            ("restrict_commenting", "BOOLEAN"),
            ("link_flair_enabled", "BOOLEAN"),
            ("min_account_age_days", "INTEGER"),        # 明文门槛 (天); NULL=未提及
            ("min_karma", "INTEGER"),
            ("flair_required", "BOOLEAN"),
            ("selfpromo_ratio_pct", "INTEGER"),
            ("rule_flags", "TEXT DEFAULT ''"),          # 命中 code, 逗号分隔
            ("rule_evidence", "TEXT DEFAULT ''"),       # JSON: code → 原文片段
            ("rules_analysis_source", "TEXT DEFAULT ''"),
            ("rules_analyzed_at", "TIMESTAMPTZ"),
            # 2026-09-17 (P0-3): 量体**一次出四个量纲** (C2 那一次请求本来就带
            # num_comments) —— -1 = 未量体 (与 posts_90d 的哨兵值同口径)。
            # posts_7d / posts_90d 是"帖", comments_7d / comments_90d 是"评论"
            # (窗口内这 100 帖带来的评论量的窗口外推, 见 backfill_sub_catalog.estimate_dimensions)。
            ("posts_7d", "INTEGER DEFAULT -1"),
            ("comments_7d", "INTEGER DEFAULT -1"),
            ("comments_90d", "INTEGER DEFAULT -1"),
            # 2026-09-18 P0: raw 指纹列 —— 声明在 SUB_CATALOG_RULES_COLUMNS (单一真源),
            #   这里**不重抄字面量** (同一份声明同时给 ensure_rules_columns 用)。
            ) + SUB_CATALOG_RULES_COLUMNS:
        if not _pg_column_exists(c, "sub_catalog", _col):
            ok &= _pg_try_ddl(c, "ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS "
                                 f"{_col} {_ddl}", f"sub_catalog.{_col}")
    # ── sub_catalog 分带轮转状态 (2026-09-15, 计划文档 §5.2 第 2/3 条) ──
    # 为什么需要: 增量腿 (`--after-latest`) **结构上补不了**"门槛放宽后才达标的老 sub"
    #   (实测 24,689 行 100% 属此类) → 覆盖只能由"全量腿按订阅数分带轮转"兜住。
    # **判据用 last_progress_at, 不用 done_at**(owner 提醒, 避免变成"没人看的表"):
    #   上游吞吐受限(深游标小页也只有 +4 行/5 分钟), "走完一轮"可能长期达不到;
    #   布尔 done 会永远 NULL 然后被巡检当故障 → 记"本轮处理数 + 上次推进时间", 推进即刷新。
    #   `last_pass_done_at` 只在**真的走到带末端**时写, 供人看, **不作告警判据**。
    # 轮转策略(定死): 接力 C6 阶段每次**认领 1 带** = last_progress_at 最旧者
    #   (NULL 视为最旧 → 新带优先); 撞 422/没走完 → cursor 已持久化, 下轮续跑。
    if not _pg_table_exists(c, "sub_catalog_band_state"):
        ok &= _pg_try_ddl(c, """CREATE TABLE IF NOT EXISTS sub_catalog_band_state (
            band              TEXT PRIMARY KEY,
            min_subs          INTEGER NOT NULL,
            max_subs          BIGINT  NOT NULL,
            cursor            BIGINT  DEFAULT 0,
            processed_total   BIGINT  DEFAULT 0,
            last_progress_at  TIMESTAMPTZ,
            last_pass_done_at TIMESTAMPTZ,
            last_pass_rows    BIGINT  DEFAULT 0,
            passes            INTEGER DEFAULT 0,
            updated_at        TIMESTAMPTZ DEFAULT now())""", "sub_catalog_band_state")
    # 2026-09-19 (owner 批"修" C6 两层假阳性): **连续零页推进遍数**。
    #   为什么加列而不是记文件: 判级 = "连续 N 遍被喂到却零页推进" (自步进, 与循环时长无关),
    #   而**判级的唯一真源必须能被看守与 ops_check 同时读** —— 落成列, 两处就用**同一条
    #   SQL 谓词** (C6_STALE_PRED / ops_check.C6_STALE_PRED, 静态守卫比对字面量)。
    #   语义: 每遍喂完由看守更新 (有推进→0, 零推进→+1); 走到带末端/每页推进也会清零。
    if not _pg_column_exists(c, "sub_catalog_band_state", "no_progress_passes"):
        ok &= _pg_try_ddl(c, "ALTER TABLE sub_catalog_band_state ADD COLUMN IF NOT EXISTS "
                             "no_progress_passes INTEGER DEFAULT 0",
                          "sub_catalog_band_state.no_progress_passes")
    for _b, _lo, _hi in (("50-100", 50, 100), ("100-500", 100, 500),
                         ("500-5k", 500, 5000), ("5k-10k", 5000, 10000),
                         ("10k-50k", 10000, 50000), ("50k-100k", 50000, 100000),
                         ("100k-1M", 100000, 1000000), ("1M+", 1000000, 10 ** 9)):
        try:
            c.execute("INSERT INTO sub_catalog_band_state (band, min_subs, max_subs) "
                      "VALUES (?, ?, ?) ON CONFLICT (band) DO NOTHING", (_b, _lo, _hi))
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"[post_store.init] 分带种子跳过 ({_b}): {e!r}", flush=True)
    return ok


# ── 删除后回收 (2026-09-17, owner "1、加") ─────────────────────────────────────
# 日清理每天删 7-8 万行 (12:17 实测 post_store 74,371 / comment_store 10,459), 留下死元组;
# 而 **autovacuum 的触发线是 `50 + 0.2×活元组`** ≈ 88 万 (4.4M 行的表) → 要一路攒到 ~1.2 GB
# 才回收。清理收尾顺手跑一次普通 VACUUM 只要几秒到一分钟, 空间立刻可复用。
#   ⚠️ **绝不 VACUUM FULL** (house 铁律: 它锁全表重写) —— 普通 VACUUM 只拿
#      SHARE UPDATE EXCLUSIVE, 不挡读写, 要的就是"标记可复用"。
#   ⚠️ 表名**只能来自这个白名单**: VACUUM 的表名不能参数化, 拼 SQL 就必须白名单校验。
VACUUM_TABLES = ("post_store", "comment_store")


def _dead_tup(c, table: str) -> int:
    """该表当前死元组数 (读共享内存统计, 零成本); 取不到 → -1。"""
    try:
        r = c.execute("SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname=?",
                      (table,)).fetchone()
        return int(r[0]) if r else -1
    except Exception:  # noqa: BLE001
        return -1


def vacuum_corpus(tables: tuple = VACUUM_TABLES, conn=None) -> dict:
    """普通 `VACUUM (ANALYZE)` 回收语料表死元组 → {表: {"dead_before","dead_after","sec"}}。

    为什么: 见 VACUUM_TABLES 注释 (autovacuum 触发线太高, 日清理后攒着不回收)。
    - 非 PG (sqlite) → **直接返回 {}**: 本函数的语义只服务生产 PG;
    - VACUUM **不能在事务块里跑** → 临时打开 autocommit, 用完恢复 (池化连接要还回去);
    - 任何一张表失败都只打印跳过, **绝不影响清理主流程**。
    """
    if not is_pg():
        return {}
    c = conn if conn is not None else _conn()
    # 传进来的 conn 若还是 sqlite (测试/嵌入) → 早退: VACUUM 语法不同, 跑了只会报错。
    #   注意 db_conn() 现在恒返回 PgConn 包装 (vibedollar_v2/pipeline/db.py), 所以不能用
    #   type(c).__module__ 判 (那是包装类); 直接判 sqlite3.Connection 最准。
    if isinstance(c, sqlite3.Connection):
        if conn is None:
            c.close()
        return {}
    out: dict = {}
    # ⚠️ VACUUM 不能在事务块里跑 → 必须开 autocommit; 而 PgConn 包装**没有转发 autocommit**
    #    (2026-09-17 实测踩到: 写 c.autocommit 是给包装对象加了个无用属性, 底层仍会自动 BEGIN
    #     → "VACUUM cannot run inside a transaction block") → 要改**底层** self._conn。
    raw = getattr(c, "_conn", None)
    old = getattr(raw, "autocommit", None)
    try:
        if raw is not None:
            raw.autocommit = True
        for t in tables:
            if t not in VACUUM_TABLES:      # 白名单: 表名要拼进 SQL, 不能来自外部
                continue
            before = _dead_tup(c, t)
            t0 = time.time()
            try:
                c.execute(f"VACUUM (ANALYZE) {t}")
                out[t] = {"dead_before": before, "dead_after": _dead_tup(c, t),
                          "sec": round(time.time() - t0, 1)}
            except Exception as e:  # noqa: BLE001 — 回收失败不影响主流程
                print(f"[post_store] VACUUM {t} 跳过 ({str(e)[:60]})")
                out[t] = None
    finally:
        if raw is not None and old is not None:
            try:
                raw.autocommit = old
            except Exception:  # noqa: BLE001
                pass
        if conn is None:
            c.close()
    return out


def _conn():
    conn = db_conn()
    # 2026-08-19: WAL + busy_timeout — 多进程 (mcp-server/v3-backend) 写冲突防护
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    init_tables(conn)
    return conn


def init_tables(conn: sqlite3.Connection | None = None) -> None:
    global _PG_SCHEMA_DONE  # R32b (2026-08-26 复评): 缺 global → 函数内赋值视为局部 → 读时 UnboundLocalError → PG 全断
    """幂等建表: products / post_store / post_store_fts (FTS5)。

    FTS 同步用代码双写 + 全量重建 (不用 trigger — FTS5 delete 命令语义脆弱,
    实测 trigger 静默失败/报 SQL logic error)。
    """
    own = conn is None
    c = conn or db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS products (
        product_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        created_at TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS post_store (
        post_id TEXT PRIMARY KEY,
        sub TEXT,
        title TEXT DEFAULT '',
        body TEXT DEFAULT '',
        author TEXT DEFAULT '',
        url TEXT DEFAULT '',
        score INTEGER DEFAULT 0,
        comments_count INTEGER DEFAULT 0,
        created_utc INTEGER DEFAULT 0,
        fetched_at TEXT,
        heat_refreshed_at INTEGER DEFAULT 0,
        heat_refresh_n INTEGER DEFAULT 0,
        heat_ok_at INTEGER DEFAULT 0)""")
    # R13 (2026-08-25): PG 模式 tsv 生成列 — 帖驱动匹配核心 (新帖自动算
    # — 原仅 pg_sync_posts 手工补一次 → 增量新帖 tsv 恒 NULL → 帖驱动
    # 候选枯竭). SQLite 模式无 tsvector 不建.
    # R13 复评: 同批补 pid 列 (原仅 pg_sync_posts 手工建 — 重建库后
    # post_driven_match 的 p.pid > %s 直接 column does not exist)
    # R32 (2026-08-26): PG 侧 pid/tsv/GIN 等 DDL 统一移到函数末尾
    # _pg_ensure_schema (存在性检查 + lock_timeout — 见该函数注释)。
    # M4 (2026-08-19): 老库补 url 列 (fts_match/lead_pool 需要)
    cols = {r[1] for r in c.execute("PRAGMA table_info(post_store)").fetchall()}
    if "url" not in cols:
        c.execute("ALTER TABLE post_store ADD COLUMN url TEXT DEFAULT ''")
    # 2026-10-18 (B: 热度刷新): 帖子赞数原为**首次入库快照** (upsert 用 INSERT OR IGNORE,
    # 之后永不更新)。两条元数据让"刷新"可被约束与解释:
    #   heat_refreshed_at — 上次**尝试**回写时刻 (0 = 从未刷新; 也用作同帖防抖)
    #   heat_refresh_n    — 已**尝试**次数 (上限见 heat_refresh 的 cap, 防无限写)
    #   heat_ok_at        — 上次**成功读数**时刻 (2026-10-18 晚追加: 档案里查不到的 id
    #                       只推尝试计数、不推这一列 —— 否则 heat_age_h 会声称一次
    #                       根本不存在的读数, 正是客户 §5.2 误判的成因)
    # 只在缺列时 ALTER (存在性判断是纯 SELECT — 与上面 url 同款, 不拿表锁)。
    for _hc, _hddl in (("heat_refreshed_at", "BIGINT DEFAULT 0"),
                       ("heat_refresh_n", "INTEGER DEFAULT 0"),
                       ("heat_ok_at", "BIGINT DEFAULT 0")):
        if _hc not in cols:
            c.execute(f"ALTER TABLE post_store ADD COLUMN {_hc} {_hddl}")
    # 2026-09-13: 原此处无条件 CREATE INDEX IF NOT EXISTS (PG 即使索引已存在
    # 也先拿表锁) → 每次 _conn() 都抢锁 → 见表尾 _pg_ensure_schema 事故注释。
    # SQLite 无此问题 (纯元数据判断), 保留原地建索引。
    if not is_pg():
        c.execute("CREATE INDEX IF NOT EXISTS idx_post_sub_utc ON post_store(sub, created_utc)")
    # FTS5 全文索引 (v3.2: M4 即做) — 2026-08-25 O4: PG 跳过
    # (兼容桥吞 VIRTUAL TABLE — PG 用 tsv 生成列 @@ websearch, 无 FTS5)
    if not is_pg():
        c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS post_store_fts
                     USING fts5(title, body)""")
    # 2026-08-21 评论级线索: comment_store (词搜采集 → 订阅匹配打分 → lead_pool)
    # 2026-09-12 (owner 定调): 去掉 `kw` 列 —— 该列建表时就有, 但上游
    # (fetch_subreddit_comments_roll / fetch_post_comments) 的评论载荷从不带 kw,
    # upsert_comments 写的一直是 '' (线上 50,016 行**全空**) → 死列。
    # 词维度的评论表现由 lead_pool.kw + product_keywords 表现列承载。
    c.execute("""CREATE TABLE IF NOT EXISTS comment_store (
        comment_id TEXT PRIMARY KEY,
        post_id TEXT DEFAULT '',
        sub TEXT DEFAULT '',
        author TEXT DEFAULT '',
        body TEXT DEFAULT '',
        url TEXT DEFAULT '',
        score INTEGER DEFAULT 0,
        fetched_at TEXT,
        created_utc BIGINT DEFAULT 0)""")   # 2026-09-13: 评论真实时间 (深度口径用)
    # 2026-09-03 双轨储备 (用户定稿 — post-store-expansion-design §5.6):
    # sub_reserve — 每 sub 储备层 (7 天浅 = 热度; 90 天深 = 命中≥3+帖量≥500)
    # cleanup_expired 按 tier 分窗口删 — 8h 巡检动态升降 (见 reserve_sync)
    c.execute("""CREATE TABLE IF NOT EXISTS sub_reserve (
        sub TEXT PRIMARY KEY,
        tier TEXT DEFAULT 'shallow',      -- shallow(7天) / deep(90天) / none
        hit_products INTEGER DEFAULT 0,   -- 命中产品数 (lead_pool 实际入池)
        pooled_posts INTEGER DEFAULT 0,   -- 入池帖数
        heat_posts INTEGER DEFAULT 0,     -- Arctic num_posts (热度 — 纯热度入 7 天)
        updated_at TEXT)""")
    # 2026-09-03 (B1 迁主库 — 用户定稿: sub_catalog = 全量注册表 — 主产品
    # 数据资产 — 服务所有客户 — 消费者 reserve_sync(热度排名)/B3(订阅匹配)
    # 均在主侧 — 原落 marketing.db (工具历史) → 迁主库同域 (营销仅消费者)
    # 列与早前 marketing_db.sub_catalog 契约一致 (无生产存量 — 干净切换)
    c.execute("""CREATE TABLE IF NOT EXISTS sub_catalog (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        display_name TEXT UNIQUE NOT NULL,     -- 真实 sub 名 (无 r/ 前缀)
        subscribers INTEGER DEFAULT 0,         -- 订阅数 (Arctic 快照)
        active_users INTEGER DEFAULT -1,       -- 活跃用户 (Arctic — 可能 null)
        num_posts INTEGER DEFAULT -1,          -- 帖总数 (Arctic _meta — 热度权威)
        public_description TEXT DEFAULT '',    -- 简介 (B3 订阅匹配数据)
        created_utc INTEGER DEFAULT 0,
        over18 INTEGER DEFAULT 0,
        topic_kw TEXT DEFAULT '',              -- 标注 (营销词命中 — 不挡入库)
        topic_score INTEGER DEFAULT 0,
        fetched INTEGER DEFAULT 0,             -- 已试拉验证 (0/1)
        posts_90d INTEGER DEFAULT -1,          -- 90 天帖量实测 (-1=未拉)
        -- 规则载体 + 结构化分析 (2026-09-14; 老库由 _pg_ensure_schema 幂等补列)
        submit_text TEXT DEFAULT '',           -- 版主自写发帖须知 (≈规则)
        description TEXT DEFAULT '',           -- 侧栏全文 (与 submit_text **语义不同**)
        rules_source TEXT DEFAULT '',          -- submit_text | public_description | ''
        rules_fetched_at TIMESTAMPTZ,
        restrict_commenting BOOLEAN,           -- NULL = 未知
        link_flair_enabled BOOLEAN,
        min_account_age_days INTEGER,          -- 明文门槛(天); NULL = 未提及
        min_karma INTEGER,
        flair_required BOOLEAN,
        selfpromo_ratio_pct INTEGER,
        rule_flags TEXT DEFAULT '',            -- 命中 code, 逗号分隔
        rule_evidence TEXT DEFAULT '',         -- JSON: code → 原文片段(可核对)
        rules_analysis_source TEXT DEFAULT '',
        rules_analyzed_at TIMESTAMPTZ,
        -- 2026-09-18 P0: raw 文本指纹 (内容判据; 算它的唯一函数 = sub_rules_map.raw_fingerprint)。
        -- 老库由 _pg_ensure_schema → SUB_CATALOG_RULES_COLUMNS 幂等补列。
        analyzed_raw_hash TEXT,
        listed_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    if not is_pg():
        c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS comment_store_fts
                     USING fts5(body)""")
    # 2026-09-12 (A: 多源回退): 详情按 post_id 回查评论正文 —— 没有这个索引时
    #   (post_id,url) 查询是全表扫 (EXPLAIN 实证 comment_store 5 万行 Seq Scan)。
    # 2026-09-13: 同 post_store — PG 侧改由 _pg_ensure_schema 存在性检查后建
    # (原无条件 DDL 每次 _conn() 抢 comment_store 表锁)。
    if not is_pg():
        c.execute("CREATE INDEX IF NOT EXISTS idx_comment_post_id ON comment_store(post_id)")
    # 2026-08-21 N1 修复: 水位去重列 (评论入池后置位 → 不再重复匹配白跑)
    try:
        ccols = {r[1] for r in c.execute("PRAGMA table_info(comment_store)").fetchall()}
        if "matched_at" not in ccols:
            c.execute("ALTER TABLE comment_store ADD COLUMN matched_at TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    # 2026-09-03 (评论线索恢复 — 帖评论富集): comment_fetch_log — 已拉过评论的
    # 帖标记 (防跨产品/跨轮重复拉同一帖评论 — Arctic link_id 请求去重)。
    # 旧 C1 (词搜 body 搜评论) 端点 Arctic /comments/search?body= 已死 (422/
    # 超时 — body 全表扫描被禁) — 采集改需求帖 (lead_pool) 评论富集。
    c.execute("""CREATE TABLE IF NOT EXISTS comment_fetch_log (
        post_id TEXT PRIMARY KEY,
        n_comments INTEGER DEFAULT 0,
        fetched_at TEXT)""")
    # 2026-09-03 (评论线索恢复 PG): comment_store tsv 生成列 — PG 无 FTS5 —
    # 评论匹配用 tsv @@ websearch (与 post_store tsv 同构)。
    # 2026-09-13: 与 post_store 的 pid/tsv/GIN 合并到 _pg_ensure_schema
    # (一次性标记仍在此处置位 —— 两处 ALTER 都完成后才置 True)。
    if is_pg() and not _PG_SCHEMA_DONE:
        _PG_SCHEMA_DONE = _pg_ensure_schema(c)
    c.commit()
    if own:
        c.close()


def ensure_product(name: str) -> int:
    """products 实体: 不存在则插入, 返回 product_id (M1 前置)。"""
    name = (name or "").strip()
    c = _conn()
    try:
        row = c.execute("SELECT product_id FROM products WHERE name=?", (name,)).fetchone()
        if row:
            return row[0]
        c.execute("INSERT OR IGNORE INTO products (name, created_at) VALUES (?,?)",
                  (name, time.strftime("%Y-%m-%d %H:%M:%S")))
        c.commit()
        row = c.execute("SELECT product_id FROM products WHERE name=?", (name,)).fetchone()
        return row[0]
    finally:
        c.close()


def _post_id(p: dict) -> str:
    """帖唯一键: 从 url 提取 reddit post id, 失败 fallback url。"""
    url = p.get("url") or ""
    m = re.search(r"reddit\.com/r/\w+/comments/([A-Za-z0-9]+)", url)
    if m:
        return m.group(1)
    if p.get("post_id"):
        return str(p["post_id"])
    return url


def upsert_posts(posts: list[dict]) -> int:
    """帖入库 (幂等): INSERT OR IGNORE by post_id; FTS 代码双写 (rowid 关联)。返回新增数。"""
    if not posts:
        return 0
    c = _conn()
    new = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        for p in posts:
            pid = _post_id(p)
            sub = norm_sub(p.get("subreddit") or p.get("sub"))
            # 2026-08-20 6.2 修复: 词搜入库 sub 常空 → 从 url /r/<sub>/ 提取
            if not sub and p.get("url"):
                m = re.search(r"/r/([A-Za-z0-9_]+)", p.get("url") or "")
                if m:
                    sub = m.group(1)
            body = (p.get("body") or "")[:BODY_TRUNCATE]
            cur = c.execute(
                "INSERT OR IGNORE INTO post_store "
                "(post_id, sub, title, body, author, url, score, comments_count, created_utc, "
                " fetched_at, flair) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (pid, sub, (p.get("title") or "")[:500], body,
                 p.get("author") or "", p.get("url") or "",
                 int(p.get("score") or 0),
                 int(p.get("comments_count") or 0),
                 int(p.get("created_utc") or int(time.time())), now,
                 (p.get("flair") or "").strip()[:200] or None))
            if cur.rowcount:
                # 双写 FTS (rowid 关联 post_store) — 2026-08-25: PG 跳过
                # (无 rowid 列 — 帖驱动用 tsv 生成列; 仅 SQLite 模式双写)
                if not is_pg():
                    rid = cur.lastrowid
                    c.execute("DELETE FROM post_store_fts WHERE rowid=?", (rid,))
                    c.execute("INSERT INTO post_store_fts(rowid, title, body) VALUES (?,?,?)",
                              (rid, (p.get("title") or "")[:500], body))
                new += 1
        c.commit()
        return new
    finally:
        c.close()


def _rebuild_fts(c: sqlite3.Connection) -> None:
    """FTS 全量重建 (清理后保证与主表一致, 8 万帖秒级)。

    2026-08-25 B2: PG 模式跳过 (无 FTS5 — 帖驱动用 tsv 列; 避免
    rowid 不存在每日静默失败)。
    """
    if is_pg():
        return
    c.execute("DELETE FROM post_store_fts")
    c.execute("INSERT INTO post_store_fts(rowid, title, body) "
              "SELECT rowid, title, body FROM post_store")
    c.commit()


# ── 清理加固参数 (2026-09-13 owner 定调: post_store/comment_store 是全部服务的根基) ──
CLEANUP_BATCH = 20000        # 每批删除行数 (每批一个短事务 — 毫秒级, 不长时间占锁)
CLEANUP_MAX_BATCHES = 300    # 单次轮次上限 (2 万 × 300 = 600 万行 — 足够一轮清完)
CLEANUP_BUDGET_S = 1200      # 单次时间预算 (20 分钟; 未清完留到下轮, 进度已持久)
_CLEANUP_LOCK_POST = 0x706F7374     # advisory lock key — 'post'
_CLEANUP_LOCK_COMMENT = 0x636D6E74  # advisory lock key — 'cmnt'


def _one(row):
    """兼容桥取单值 (PG dict-like 行对象 / sqlite tuple 均可)。"""
    if row is None:
        return None
    try:
        return row[0]
    except Exception:
        try:
            return list(row.values())[0]
        except Exception:
            return None


def post_sub_utc_bound(c, sub: str, agg: str = "max"):
    """单 sub 的 post_store.created_utc 边界 (agg='max'/'min') —— 大小写安全。

    2026-09-16 (sub 名大小写审计): 入库 sub 的大小写**不由我们决定** ——
    upsert_posts 取的是上游回包的 subreddit (provider 实测: 请求
    sideproject / SIDEPROJECT 都返回 r/SideProject), 而 norm_sub 只剥 r/ 前缀
    **不小写** → 线上 post_store **52.2% 行** sub <> lower(sub)
    (3,345,586/6,403,242), comment_store 67,166 行。状态侧 (sub_pull_state /
    sub_monitor) 却混有小写名 (来源 lead_pool 与用户输入), 实测 **24 个** sub 命中
    "小写状态名 vs 驼峰 post_store" 的失配: saas/seo/ppc/sideproject/postgresql…

    精确 WHERE sub=? 恒返回 NULL 的后果:
      · _check_pause_signals "7 天无新帖 → 判死" 永不触发 (死 sub 一直拉);
      · _finalize_paused "供给恢复 → 复活" 永不触发 (该复活的反被 retire);
      · reserve_sync 深补拉守卫失效 → 已有 60d 语料仍被排 90d 深拉 (白烧额度)。

    **为什么不直接写 LOWER(sub)=?** (实测 EXPLAIN, 最大 sub SideProject 25,378 行):
      · 精确 sub=?           → Index Only Scan Backward (idx_post_sub_utc),
                               Heap Fetches 0-1, **0.09 ms**
      · LOWER(sub)=lower(?)  → Bitmap Heap Scan (idx_post_sub_lower), 回表
                               25,378 行, **17-37 ms**
    差 200-400 倍, 而这是每 tick 每 sub 都跑的热路径 → **先精确 (快路径, 覆盖
    99.9%), 未命中再 LOWER 兜底**。兜底完备: post_store 实测同 sub 大小写变体
    **0 组** (变体只存在于状态表) → 不存在"精确命中一半 + 兜底再补一半"的拼接
    风险, 精确命中即可直接返回, 无需合并两个结果集。

    与 2026-09-13 cleanup_expired 的定调一致 (那次结论: 大小写混杂是现实, 消费侧
    一律 LOWER()) —— 本函数只补上当时漏掉的几处精确匹配。**不动存储**: 统一小写
    必须连 norm_sub 一起改, 否则每次 upsert 都把上游驼峰写回, 迁移会被逐步抹掉。
    """
    if agg not in ("max", "min"):
        raise ValueError("post_sub_utc_bound: bad agg %r" % (agg,))
    s = str(sub or "").strip()
    if not s:
        return None
    fn = "MAX" if agg == "max" else "MIN"
    row = c.execute("SELECT " + fn + "(created_utc) FROM post_store WHERE sub=?",
                    (s,)).fetchone()
    v = _one(row)
    if v:
        return v
    # 精确未命中 (或只有 created_utc=0 的行) → 小写兜底
    row = c.execute("SELECT " + fn + "(created_utc) FROM post_store "
                    "WHERE LOWER(sub)=?", (s.lower(),)).fetchone()
    return _one(row)


def _advisory_lock(c, key: int) -> bool:
    """PG 会话级 advisory lock — 跨进程/跨服务互斥 (防两个清理同时删同一批行)。

    异常时返回 True (宁可跑清理, 也不要静默不清理 — 老库/兼容桥不支持时退化)。
    """
    try:
        return bool(_one(c.execute("SELECT pg_try_advisory_lock(?)", (key,)).fetchone()))
    except Exception:
        return True


def _prepare_id_queue(c, name: str, col: str) -> None:
    """建 TEMP 待删队列表 (会话级; 先 DROP 防池化连接残留)。"""
    c.execute(f"DROP TABLE IF EXISTS {name}")
    c.execute(f"CREATE TEMP TABLE {name} ({col} TEXT PRIMARY KEY)")


def _drain_id_queue(c, name: str, table: str, col: str = "post_id",
                    t_start: float | None = None) -> int:
    """把队列表里的 id 按批从主表删掉 (每批一事务 + 时间预算), 返回实删行数。

    为什么先物化再分批: 原单条 DELETE 删 100 万+ 行要跑 4.5 小时, 全程持
    RowExclusiveLock (任何 DDL 迁移排队), 且一旦进程被杀**整批回滚**。
    现: 物化只读 (ACCESS SHARE — 不挡读写) + 分批提交 (进度持久, 中断只丢
    最后一批) + 批间可自由 DDL/写入。
    t_start = 本轮清理起点 (预算含物化耗时 — 整轮不超过 CLEANUP_BUDGET_S)。
    """
    total, batch = 0, 0
    t0 = t_start if t_start is not None else time.time()
    while batch < CLEANUP_MAX_BATCHES:
        if time.time() - t0 > CLEANUP_BUDGET_S:
            left = _one(c.execute(f"SELECT COUNT(*) FROM {name}").fetchone())
            print(f"[post_store] {table} 清理时间预算 {CLEANUP_BUDGET_S}s 到 "
                  f"— 已删 {total} 行, 剩 {left} 行下轮继续")
            break
        cur = c.execute(
            f"WITH d AS (DELETE FROM {table} WHERE {col} IN "
            f"(SELECT {col} FROM {name} LIMIT ?) RETURNING {col}) "
            f"DELETE FROM {name} WHERE {col} IN (SELECT {col} FROM d)",
            (CLEANUP_BATCH,))
        n = cur.rowcount or 0
        c.commit()
        total += n
        batch += 1
        if n == 0:
            break
        if batch % 10 == 0:
            print(f"[post_store] {table} 清理进度: 已删 {total} 行 "
                  f"({batch} 批 / {time.time() - t0:.0f}s)")
    try:
        c.execute(f"DROP TABLE IF EXISTS {name}")
        c.commit()
    except Exception:
        pass
    return total


def keep_cap_for_subscribers(subscribers: int) -> int:
    """**保留上限 = 取货帽** (纯函数, 与 scripts/shallow_pool_sweep._target() 同源)。

    两处必须同值, 否则"拉进来、下一轮就删" (硬约束①) 或该留的没留。
    tests/test_retention_ceiling.py 用一张订户数网格**交叉断言**这两个函数一致。
    """
    s = int(subscribers or 0)
    if s >= SUB_BAND_100K:
        return SUB_CAP_100K
    if s >= SUB_BAND_20K:
        return SUB_CAP_20K
    return SHALLOW_KEEP_TOP


def _sub_cap_sql() -> str:
    """每个 sub 的保留上限 (按 sub_catalog.subscribers 分档) —— 供排名子查询 LEFT JOIN。

    键与 C6 的 upsert 冲突键一致: LOWER(btrim(regexp_replace(display_name,'^/?r/','','i')))
    (sub_catalog 那条表达式索引就是它)。**查不到的 sub 由调用处 COALESCE 兜到小档** ——
    与 _target() 的 else 分支同口径。
    """
    return (f"SELECT LOWER(btrim(regexp_replace(display_name,'^/?r/','','i'))) AS sub, "
            f"CASE WHEN COALESCE(subscribers,0) >= {SUB_BAND_100K} THEN {SUB_CAP_100K} "
            f"WHEN COALESCE(subscribers,0) >= {SUB_BAND_20K} THEN {SUB_CAP_20K} "
            f"ELSE {SHALLOW_KEEP_TOP} END AS cap FROM sub_catalog")


def _keep_rank_sql(alias: str, table: str, key: str, ts_col: str,
                     scope: str, per_sub_cap: bool = False) -> str:
    """**上限语义**的排名子条件 (2026-09-16 owner 决策 P0-4)。

    返回 "该行排名 **超过上限 N**" 的 NOT EXISTS 片段 (N 由调用处 ? 绑定),
    调用处把它作为**独立一条腿**: 删「**超出窗口**」的那条腿 ∪ 本片段这条腿 —— 并集 = OR 语义,
    `ON CONFLICT DO NOTHING` 自动去重。

    ⚠️ **为什么不用字面 `OR`** (2026-09-16 实测, 生产库 EXPLAIN): 写成
    `WHERE (created_utc < ? OR NOT EXISTS(...))` 时 PG **拿不到 anti-join 计划** ——
    计划退化成一外层行一次的 `SubPlan`(`WindowAgg` 被逐行重算), 代价估到 **8.76e12**
    (非 deep 腿) / **5.8e9** (deep 腿) —— 就是 2026-09-13 那次 4.5h DELETE 的同一类事故。
    拆成两条 INSERT 后每条腿各自是"纯过滤"或"纯 NOT EXISTS 反连接" → 回到 Hash Anti Join
    (与旧"保底"版同形状); 实测与口径见 docs/core/02-data-model.md §5。
    旧语义 (保底/下限) 是**同一条腿里** `AND NOT EXISTS` —— 只删「既超窗又不在最新 N 内」的行,
    于是 N=3000 时窗口被完全架空 (见 cleanup_expired docstring)。
    仍一律 NOT EXISTS 反连接, **绝不用 NOT IN (子查询)** —— 原因见 cleanup_expired 2026-09-13 注。

    per_sub_cap=True → 上限取该 sub 在 sub_catalog 的**档位帽** (LEFT JOIN + COALESCE 兜底);
    False → 直接用调用处绑定的常量 ?。
    ⚠️ 加了 JOIN 之后仍是 **Hash Anti Join** (2026-09-16 生产库 EXPLAIN 验过: 2.25e6 vs
    常量版 2.16e6, 同量级) —— 别退回"字面 OR"那种写法 (那会掉到 8.76e12)。
    """
    sub_l = "LOWER(sub) AS sub_l, " if per_sub_cap else ""
    join = f" LEFT JOIN ({_sub_cap_sql()}) c ON c.sub = t.sub_l" if per_sub_cap else ""
    cap = "COALESCE(c.cap, ?)" if per_sub_cap else "?"
    return (f"NOT EXISTS (SELECT 1 FROM ("
            f"SELECT {key}, {sub_l}row_number() OVER ("
            f"PARTITION BY LOWER(sub) ORDER BY {ts_col} DESC) rn "
            f"FROM {table} WHERE {scope}) t{join} "
            f"WHERE t.{key} = {alias}.{key} AND t.rn <= {cap})")


def cleanup_expired(now_ts: int | None = None) -> int:
    """储备层滚动清理 (2026-09-03 双轨 → v2.2 口径, 见 docs/sub-anchor-search-
    redesign-20260909.md §3.1.4): 按 sub_reserve.tier 分窗口删。

    - deep (90 天深储备 — 被评分验证 delivered ≥10 的 sub):
      删 >90 天 **或** 该 sub 排名 > DEEP_KEEP_TOP(30000)
    - shallow/none (浅储备): 删 >30 天 **或** 该 sub 排名 > **该 sub 的档位帽**
      (>=100k 订阅 800 / 20k–100k 1500 / 其余 300 = 与取货帽同值 —— 硬约束①)
  **2026-09-16 (owner 决策 P0-4)**: 保留规则由「**保底(下限)**」改为「**上限**」, 浅窗 7 → 30 天。
  旧口径 = max(7d 窗口, 最近 3000 条) → 实测 34,929 个非 deep sub 的 7 天帖量中位数只有 5 条
  (仅 3 个 ≥3000) → max 恒等于 3000 → **7 天窗从未生效**, 保留规则事实上不删 (只删 1,214 行 /
  6.31M = 0.019%)。改成「超窗 **或** 超排名上限」后两个旋钮都真生效 —— 实测 30 天非 deep 行
  4,673,860 (32,102 个 sub), 其中「超 300」2,119,522 行, 加「超 30 天」后首轮一次性删 ~3.7M 行,
  存量 6.31M → ~2.55M 行 (−60%), 语料盘天花板 ≈ 16.6 GB。
  ⚠️ 该常量**不再被取货复用**: 队列 roll 上限已拆成 BULK_PULL_CAP(3000)。
    无 sub_reserve 记录 → 默认 shallow。

    2026-09-13 三处加固 (owner: "post_store/comment_store 是全部服务的根基"):
    ① 分批删除 (物化待删 id → 每批 2 万行短事务提交) — 见 _drain_id_queue;
    ② **大小写归一**: 源数据 sub 大小写混杂 (线上 53% 行 sub <> lower(sub),
       如 DogAdvice/dogadvice)。原 tier 判断 `sub IN (deep 清单)` 与
       `PARTITION BY sub` **区分大小写** → 拼写不同的 deep sub 帖被按 7 天浅层
       **误删**(静默数据损失), 每 sub 保底 3000 也被拆散。现统一 LOWER(sub)
       (匹配侧 fts_match 本就是 LOWER(sub) IN (清单) — 此处与之对齐);
    ③ 互斥 + 统计: advisory lock 防并发清理; 结尾 ANALYZE (线上 last_analyze
       长期为 '-' → 规划器无统计, 大表查询易选坏计划)。
    """
    now_ts = now_ts or int(time.time())
    c = _conn()
    try:
        if not _advisory_lock(c, _CLEANUP_LOCK_POST):
            print("[post_store] cleanup_expired: 已有清理在进行 — 本次跳过")
            return 0
        # 窗口**单一真源**: 天数一律由 retention_window_days 给 (deep 90 / 其余 30),
        # 不在清理腿里另写数字 —— C2 写入过滤调的是同一个函数 (见其 docstring)。
        deep_cutoff = now_ts - retention_window_days(DEEP_TIER) * 86400      # 90 天
        shallow_cutoff = now_ts - retention_window_days("shallow") * 86400   # 30 天
        # 2026-09-12 (owner 定调 C): **已交付**的帖子不参与滚动清理 ——
        #   交付物正文的可靠性不该依赖语料保留窗 (交付快照在 delivered_log.body;
        #   这里额外保住语料行, 便于回溯原文/复核上下文)。列不存在时 (老库未迁移)
        #   退化为原行为, 不让清理任务整体失败。
        _dl_cols = {r[1] for r in c.execute(
            "PRAGMA table_info(delivered_log)").fetchall()}
        # 2026-09-13 (关键): 一律用 NOT EXISTS 反连接, **绝不用 NOT IN (子查询)**。
        # 实测 EXPLAIN: `post_id NOT IN (SELECT ... window ...)` 时 PG 不 hash 该
        # 子计划, 而是 Materialize 后**逐外层行重扫** 110 万行结果集
        # (Filter: NOT (SubPlan 3)) → 总代价 1295 亿 → 就是当日那条 DELETE 跑
        # 4.5 小时/物化 12 分钟不结束的原因。改 NOT EXISTS 后 PG 走
        # Hash Anti Join: 代价 71.6 万 (便宜 18 万倍)。
        keep = (" AND NOT EXISTS (SELECT 1 FROM delivered_log d "
                "WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')"
                if "post_id" in _dl_cols else "")
        deep_p = ("LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        # 不带别名的同义写法: 排名子查询里是**裸** post_store, 不能用 p. 前缀
        deep = ("LOWER(sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        ndeep = ("LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        ndeep_p = ("LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        _prepare_id_queue(c, "_expired_ids", "post_id")
        started = time.time()   # 本轮起点 (预算含物化耗时)
        # 上限语义 = 两条腿的**并集** (并集 == OR; 拆腿是为了保住 anti-join 计划, 见 _keep_rank_sql):
        #   腿① 超窗 (纯过滤) / 腿② 排名超上限 (纯 NOT EXISTS 反连接)
        _deep_rank = _keep_rank_sql("p", "post_store", "post_id", "created_utc", deep)
        # 非 deep: 上限**按订户分档** (= 该 sub 的取货帽 300/800/1500) —— 硬约束①
        _ndeep_rank = _keep_rank_sql("p", "post_store", "post_id", "created_utc", ndeep,
                                     per_sub_cap=True)
        for _scope_p, _cut, _rank_sql, _top in (
                (deep_p, deep_cutoff, _deep_rank, DEEP_KEEP_TOP),
                (ndeep_p, shallow_cutoff, _ndeep_rank, SHALLOW_KEEP_TOP)):
            # 腿①: 超窗 (deep: 90 天 / 非 deep: 30 天)
            c.execute(f"INSERT INTO _expired_ids (post_id) "
                      f"SELECT p.post_id FROM post_store p "
                      f"WHERE p.created_utc < ? AND {_scope_p}{keep} "
                      f"ON CONFLICT DO NOTHING",
                      (_cut,))
            # 腿②: 排名 > 上限 (deep: 30000 / 非 deep: 该 sub 的档位帽 300/800/1500)
            c.execute(f"INSERT INTO _expired_ids (post_id) "
                      f"SELECT p.post_id FROM post_store p "
                      f"WHERE {_rank_sql} AND {_scope_p}{keep} "
                      f"ON CONFLICT DO NOTHING",
                      (_top,))
        c.commit()  # 物化只读扫描期间随时可回滚, 这里先落盘待删集合
        queued = _one(c.execute("SELECT COUNT(*) FROM _expired_ids").fetchone())
        print(f"[post_store] cleanup 待删集物化: {queued} 行 / {time.time() - started:.1f}s")
        n = _drain_id_queue(c, "_expired_ids", "post_store", t_start=started)
        if n:
            _rebuild_fts(c)
            try:
                c.execute("ANALYZE post_store")   # 规划器统计 (大表查询用)
            except Exception as e:  # noqa: BLE001
                print(f"[post_store] cleanup ANALYZE 跳过 ({str(e)[:50]})")
        c.commit()
        return n
    finally:
        try:
            c.execute("SELECT pg_advisory_unlock_all()")  # 池化连接必须显式释放
            c.commit()
        except Exception:
            pass
        c.close()


# ── 储备分层阈值 (2026-09-09 v2.2 — docs/sub-anchor-search-redesign 定稿) ──
# 价值口径统一为"评分相关 delivered" (raw 命中只作试货入口, 不参与升降):
#   用户定调 (2026-09-09): "靠命中 product 决定升降不合适, 统一语义,
#   以评分相关为准" (附录 A: raw 89.6% 命中是泛帖假象, relevant 4.6% 才真)。
# 分层: sub_reserve.tier ∈ deep / high / low
DEEP_DELIVERED = 10     # deep (90d 深储备): 累计 delivered ≥10 (稳定交付)
HIGH_DELIVERED_7D = 1   # high (高频): 近 7d 窗 delivered ≥1 (轻验证 — Q3 N=1)
LOW_PRUNE_DAYS = 30     # low 退池: 30d 无清单引用 且 无 delivered → 出池
# 弃用 (2026-09-09): 原 raw 口径与热度腿常量 — 保留供 git 历史/审计引用
# DEEP_MIN_PRODUCTS = 3   (raw: 命中 ≥3 产品 — 弃用)
# DEEP_MIN_POOLED  = 40   (raw: 入池 ≥40 — 弃用)
# SHALLOW_TOP_N = 500 / CATALOG_HEAT_MIN_ROWS = 3000  (热度腿 — 2026-09-09 S1 退役)
# 2026-09-03 (B1 迁主库): sub_catalog 入库黑名单 — 垃圾/NSFW/泛主题
# (与早前 scripts/sub_catalog.py BLOCK_SUB 对齐 — 主侧注册表自己的口径 —
# 宁缺勿猜 — 泛娱乐大 sub 占浅储备容量无需求信号)
CATALOG_BLOCK = {"announcements", "funny", "gaming", "askreddit", "pics",
                 "aww", "worldnews", "todayilearned", "videos", "politics",
                 "nsfw", "gonewild", "memes", "dankmemes", "cryptocurrency",
                 "wallstreetbets", "relationship_advice", "amitheasshole",
                 "tifu", "technology", "movies", "music", "television",
                 "sports", "news", "science", "askscience", "explainlikeimfive",
                 "lifehacks", "food", "travel", "art", "books", "history"}


def _catalog_conn_guard():
    """catalog 查询/写入统一连接 (init_tables 已建表)。"""
    c = _conn()
    return c


def _bool_or_none(v):
    """三态布尔: None = 接口没给(未知) / True / False。

    为什么不直接 `bool(v)`: `bool(None)` = False 会把"**未知**"写成"**无要求**" ——
    假事实比空值危险 (owner 纪律: 宁缺勿猜)。
    """
    return None if v is None else bool(v)


def catalog_upsert(rows: list[dict]) -> int:
    """sub_catalog 入库 (幂等 upsert — sub_catalog.py 扫描工具调用 —
    2026-09-03 B1 迁主库后主侧统一写入)。

    rows: [{display_name, subscribers, active_users, num_posts,
            public_description, created_utc, over18, topic_kw, topic_score}]
    """
    if not rows:
        return 0
    c = _conn()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    try:
        for r in rows:
            name = str(r.get("display_name") or "").strip()
            if not name:
                continue
            cur = c.execute(
                "INSERT INTO sub_catalog (display_name, subscribers, "
                "active_users, num_posts, public_description, created_utc, "
                "over18, topic_kw, topic_score, submit_text, description, "
                "rules_source, rules_fetched_at, restrict_commenting, "
                "link_flair_enabled, fetched, posts_90d, listed_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,-1,?,?) "
                # 2026-09-16 修 (C6 死循环): 冲突目标原写 `ON CONFLICT(display_name)`,
                # 而 sub_catalog 上有**两个**唯一索引 —— 裸列 sub_catalog_display_name_key
                # 与**归一化表达式** uq_sub_catalog_norm。当传入的裸名不同、归一化后相同
                # (如 r/solodevelopment vs 已有 solodevelopment) 时, 前者不触发、后者触发
                # → UniqueViolation → **整条语句失败** → 该带永不推进(实测 C6 在一带上
                # 空转 15 轮、目录 139231→139231 零增长)。
                # 冲突目标必须与唯一索引**逐字一致**。
                "ON CONFLICT(lower(btrim(regexp_replace(display_name, "
                "'^/?r/', '', 'i')))) DO UPDATE SET subscribers="
                "excluded.subscribers, active_users=excluded.active_users, "
                "num_posts=excluded.num_posts, "
                "public_description=excluded.public_description, "
                "created_utc=excluded.created_utc, over18=excluded.over18, "
                "topic_kw=excluded.topic_kw, topic_score=excluded.topic_score, "
                # 规则文本: **新值非空才覆盖** —— 重扫时接口偶发返空不该抹掉已有规则
                # (与 upsert_comments 的 fill-if-empty 同族纪律)。
                "submit_text=CASE WHEN excluded.submit_text <> '' "
                "THEN excluded.submit_text ELSE sub_catalog.submit_text END, "
                "description=CASE WHEN excluded.description <> '' "
                "THEN excluded.description ELSE sub_catalog.description END, "
                "rules_source=CASE WHEN excluded.rules_source <> '' "
                "THEN excluded.rules_source ELSE sub_catalog.rules_source END, "
                "restrict_commenting=COALESCE(excluded.restrict_commenting, "
                "sub_catalog.restrict_commenting), "
                "link_flair_enabled=COALESCE(excluded.link_flair_enabled, "
                "sub_catalog.link_flair_enabled), "
                "rules_fetched_at=COALESCE(excluded.rules_fetched_at, "
                "sub_catalog.rules_fetched_at), "
                "updated_at=excluded.updated_at",
                (name, int(r.get("subscribers") or 0),
                 int(r.get("active_users") if r.get("active_users") is not None else -1),
                 int(r.get("num_posts") if r.get("num_posts") is not None else -1),
                 str(r.get("public_description") or "")[:2000],
                 int(r.get("created_utc") or 0),
                 1 if r.get("over18") else 0,
                 str(r.get("topic_kw") or ""),
                 int(r.get("topic_score") or 0),
                 str(r.get("submit_text") or "")[:4000],
                 str(r.get("description") or "")[:4000],
                 str(r.get("rules_source") or ""),
                 r.get("rules_fetched_at") or now,
                 _bool_or_none(r.get("restrict_commenting")),
                 _bool_or_none(r.get("link_flair_enabled")), now, now))
            n += cur.rowcount
        c.commit()
        return n
    finally:
        c.close()


def catalog_ensure(sub: str, conn=None) -> bool:
    """**写穿登记**: 把"我们在用的 sub"补进 sub_catalog (缺行才插, 幂等)。

    2026-09-13 (owner 定调 ①): sub_catalog 原先**只由枚举扫描写入**
    (`scripts/sub_catalog.py --min <订阅门槛>`), 而 `product_sub_list`(订阅清单) /
    `sub_monitor`(拉取池) 的写入路径**从不登记** → 用户/agent 自己要的 niche sub
    (订阅数低于扫描门槛) 永远不在注册表 → P2 (`shallow_pool_sweep` 只遍历
    sub_catalog) 补不了它的货 (B3 发现腿`sub_discovery` 也已于 2026-09-21 删除)。
    实测缺口: 207 锚点里 **45 个**不在目录; 1156 个出过线索的 sub 里
    **145 个**不在目录。
    插入行 `fetched=0 / num_posts=-1`(未知) → C2 回填下一轮补体量。
    返回 True = 新登记; False = 已在目录。
    """
    s = norm_sub(sub)
    if not s:
        return False
    own = conn is None
    c = conn or _conn()
    try:
        row = c.execute("SELECT 1 FROM sub_catalog WHERE LOWER(display_name)=LOWER(?)",
                        (s,)).fetchone()
        if row:
            return False
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        c.execute("INSERT OR IGNORE INTO sub_catalog "
                  "(display_name, subscribers, active_users, num_posts, "
                  " public_description, created_utc, over18, topic_kw, topic_score, "
                  " fetched, posts_90d, listed_at, updated_at) "
                  "VALUES (?,0,-1,-1,'',0,0,'',0,0,-1,?,?)", (s, now, now))
        if own:
            c.commit()
        return True
    finally:
        if own:
            c.close()


def catalog_register_used() -> dict:
    """**一次性补登记**: 把"我们在用的 sub"(四路并集) 全部补进 sub_catalog。

    来源: 订阅清单 `product_sub_list` / 拉取池 `sub_monitor` / 评论语料
    `comment_store` / 出过线索 `lead_pool`。幂等 (NOT EXISTS + ON CONFLICT)。
    owner 定调 ②: 存量缺口一次性补齐, 之后由 `catalog_ensure` 写穿维持。
    """
    c = _conn()
    try:
        # 2026-09-14: 源集与守卫都必须用**与唯一索引同一套归一化**
        # (lower + btrim + 去 r/ 前缀)。原来只 `lower(x)`: 源里一个 `r/SaaS`
        # 或带空白的值会绕过 `NOT EXISTS` 守卫, 再撞上刚建的
        # uq_sub_catalog_norm → **整条 INSERT 失败**(语句级, 一行都进不去)。
        # 归一化表达式必须与 index 定义逐字一致, 否则等于没对齐。
        _NORM = "lower(btrim(regexp_replace({c}, '^/?r/', '', 'i')))"
        src = ("SELECT DISTINCT " + _NORM.format(c="x") + " AS s FROM ("
               " SELECT sub AS x FROM product_sub_list"
               " UNION SELECT sub FROM sub_monitor"
               " UNION SELECT sub FROM comment_store"
               " UNION SELECT subreddit FROM lead_pool) t "
               "WHERE COALESCE(x,'') <> ''")
        n_all = _one(c.execute(f"SELECT COUNT(*) FROM ({src}) u").fetchone())
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        _cur = c.execute(
            "INSERT INTO sub_catalog "
            "(display_name, subscribers, active_users, num_posts, "
            " public_description, created_utc, over18, topic_kw, topic_score, "
            " fetched, posts_90d, listed_at, updated_at) "
            f"SELECT u.s,0,-1,-1,'',0,0,'',0,0,-1,?,? FROM ({src}) u "
            "WHERE NOT EXISTS (SELECT 1 FROM sub_catalog sc "
            "                  WHERE " + _NORM.format(c="sc.display_name") + " = u.s) "
            # 同上: 冲突目标对齐 uq_sub_catalog_norm (归一化表达式), 不是裸 display_name。
            "ON CONFLICT (lower(btrim(regexp_replace(display_name, "
            "'^/?r/', '', 'i')))) DO NOTHING", (now, now))
        ins = getattr(_cur, "rowcount", None)      # 2026-09-13: rowcount 在**游标**上
        if ins is None:                            # (连接对象没有 — 用 _one 兜底)
            ins = _one(c.execute(
                f"SELECT COUNT(*) FROM ({src}) u "
                "WHERE NOT EXISTS (SELECT 1 FROM sub_catalog sc "
                "                  WHERE " + _NORM.format(c="sc.display_name")
                + " = u.s)").fetchone())
        c.commit()
        return {"sources": int(n_all or 0), "inserted": int(ins or 0)}
    finally:
        c.close()


def catalog_count() -> int:
    """注册表行数 (0 = 未扫 — 调用方降级备用热度源)。"""
    c = _conn()
    try:
        r = c.execute("SELECT COUNT(*) FROM sub_catalog").fetchone()
        return int(r[0]) if r else 0
    finally:
        c.close()


def catalog_band_rows() -> list[dict]:
    """分带轮转状态 (按订阅数带宽升序) —— 供巡检/诊断读。"""
    c = _conn()
    try:
        out = []
        for r in c.execute(
                "SELECT band, min_subs, max_subs, cursor, processed_total, "
                "last_progress_at, last_pass_done_at, last_pass_rows, passes, "
                "COALESCE(no_progress_passes, 0) "
                "FROM sub_catalog_band_state ORDER BY min_subs"):
            out.append({
                "band": r[0], "min_subs": r[1], "max_subs": r[2],
                "cursor": int(r[3] or 0), "processed_total": int(r[4] or 0),
                "last_progress_at": str(r[5]) if r[5] else "",
                "last_pass_done_at": str(r[6]) if r[6] else "",
                "last_pass_rows": int(r[7] or 0), "passes": int(r[8] or 0),
                "no_progress_passes": int(r[9] or 0),
            })
        return out
    finally:
        c.close()


def catalog_band_next() -> dict | None:
    """**轮转策略**（唯一需要定死的一条）：认领 = last_progress_at 最旧者优先。

    NULL 视为最旧 → **没碰过的带先跑**（这正是"补覆盖"要的：低订阅带从来就是空白）。
    撞 422 / 没走完**不算完成** —— cursor 已持久化，该带下轮会被再次选中并续跑，
    所以"卡住"不会饿死其它带。
    """
    c = _conn()
    try:
        r = c.execute(
            "SELECT band, min_subs, max_subs, cursor FROM sub_catalog_band_state "
            "ORDER BY last_progress_at NULLS FIRST, min_subs LIMIT 1").fetchone()
        if not r:
            return None
        return {"band": r[0], "min_subs": r[1], "max_subs": r[2], "cursor": int(r[3] or 0)}
    finally:
        c.close()


def catalog_band_get(band: str) -> dict | None:
    """按名字取一带 (--band <name> 用)。"""
    c = _conn()
    try:
        r = c.execute("SELECT band, min_subs, max_subs, cursor FROM sub_catalog_band_state "
                      "WHERE band=?", (band,)).fetchone()
        if not r:
            return None
        return {"band": r[0], "min_subs": r[1], "max_subs": r[2], "cursor": int(r[3] or 0)}
    finally:
        c.close()


def catalog_band_progress(band: str, cursor: int, rows: int) -> None:
    """记一带的**推进**（每拉完一页调用）—— 推进即刷新 last_progress_at（告警判据）。

    2026-09-19: 顺手把**连续零页推进遍数**清零 —— "页在推进"是最强的"喂到"正判据,
    与看守每遍写的 CASE 同向 (双保险; 见 init_tables 里那列的注释)。
    """
    c = _conn()
    try:
        c.execute("UPDATE sub_catalog_band_state SET cursor=?, "
                  "processed_total=COALESCE(processed_total,0)+?, "
                  "last_progress_at=now(), no_progress_passes=0, updated_at=now() "
                  "WHERE band=?",
                  (int(cursor), int(rows), band))
        c.commit()
    finally:
        c.close()


def catalog_band_complete(band: str, rows_this_pass: int) -> None:
    """一带**真的走到末端**：重置游标（下轮从头再走一遍以捕获门槛变化）+ 记完成轮次。

    注意：这里写的是 `last_pass_done_at`（供人看），**不是**告警判据。
    2026-09-19 (owner 批"修"): 但它同时是"**已喂到**"的正判据之一 —— 判 stale 时
    `last_progress_at` **与** `last_pass_done_at` **都**过窗才算数 (见看守 C6_STALE_PRED),
    所以走到带末端必须把 `no_progress_passes` 清零, 否则"走完却没新行"的带会被算成零推进。
    """
    c = _conn()
    try:
        c.execute("UPDATE sub_catalog_band_state SET cursor=0, "
                  "last_pass_done_at=now(), last_pass_rows=?, "
                  "passes=COALESCE(passes,0)+1, last_progress_at=now(), "
                  "no_progress_passes=0, updated_at=now() "
                  "WHERE band=?", (int(rows_this_pass), band))
        c.commit()
    finally:
        c.close()


def catalog_top_heat(n: int = 500) -> list[dict]:
    """num_posts 热度 top N — [弃用 2026-09-09 S1: 热度腿退役, reserve_sync
    不再调用; 保留供手动/历史引用]。排除黑名单/NSFW。"""
    c = _conn()
    try:
        if not CATALOG_BLOCK:
            rows = c.execute(
                "SELECT display_name, subscribers, active_users, num_posts "
                "FROM sub_catalog WHERE num_posts > 0 AND over18 = 0 "
                "ORDER BY num_posts DESC LIMIT ?", (int(n),)).fetchall()
        else:
            marks = ",".join("?" * len(CATALOG_BLOCK))
            rows = c.execute(
                "SELECT display_name, subscribers, active_users, num_posts "
                "FROM sub_catalog WHERE num_posts > 0 AND over18 = 0 "
                f"AND display_name NOT IN ({marks}) "
                "ORDER BY num_posts DESC LIMIT ?",
                list(CATALOG_BLOCK) + [int(n)]).fetchall()
        return [{"sub": str(r[0]), "subscribers": int(r[1] or 0),
                 "active_users": int(r[2] if r[2] is not None else -1),
                 "num_posts": int(r[3] or 0)} for r in rows]
    finally:
        c.close()


# 2026-10-18 (owner 定调: "取多少由用户决定"): 上限 100 → 1000 —— 它只是**防拉爆内存**的
# 安全阀, 不是产品口径; 想要更深用 offset 翻页。带正文时单条按 body_max_chars 截断。
TOP_POSTS_MAX_LIMIT = 1000
TOP_POSTS_BODY_MAX = 20000


HEAT_TOP_K = 100          # 每个 sub 只看榜前 K 名（"会被谁看到"的上界）
HEAT_RECENT_DAYS = 14     # 帖龄 <= 这些天算"还在动"，允许多刷几次


def heat_candidates_aging(limit: int = 500, age_lo_h: int = 48, age_hi_h: int = 72,
                          max_attempt: int = 2) -> list:
    """按**帖龄**挑待回刷的帖：刚过 48h、且从未成功读过。**不限 sub、不看 score。**

    ## 为什么不能拿 score 当筛选门槛（2026-10-19 owner 纠正，这是个逻辑循环）

    `post_store.score` 是**首次入库快照**（upsert_posts 用 INSERT OR IGNORE，
    全仓没有一处 UPDATE）。用快照分数去筛"值得回刷的帖"等于：
    一条快照 1 赞、真实 500 赞的爆款**永远进不了候选**，而那恰恰最该被修正。
    所以本口径**完全不看 score**。

    ## 与 heat_candidates 的分工

    · heat_candidates        —— 榜上口径（每 sub 前 K 名，90 天窗），保"会被看到"的帖准
    · heat_candidates_aging  —— 帖龄口径（48–72h，全库），保"刚定型"的帖准
    两者时间窗基本不重叠，应共享同一轮的 BATCH 预算。

    ## 口径

    · 帖龄 [age_lo_h, age_hi_h]（默认 48–72h）：刚过定型线、还没被刷过
    · `heat_ok_at = 0`：从未**成功**读到（读不到的只推 heat_refreshed_at，不写它）
    · `heat_refresh_n < max_attempt`：兜底，防"档案里查不到"的帖被无限重选
    · 排序 `created_utc ASC`：越快过 48h 的越优先

    ## 规模（2026-10-19 全库实测）

    48–72h 窗口约 **38,206 条/天 = 1,592 条/小时**。
    要追上需 BATCH=500 + 间隔 900s（2,000/h）。
    """
    try:
        lim = max(1, min(int(limit or 500), 2000))
    except (TypeError, ValueError):
        lim = 500
    now = int(time.time())
    lo = now - max(1, int(age_hi_h)) * 3600
    hi = now - max(1, int(age_lo_h)) * 3600
    c = _conn()
    try:
        ph = "%s" if is_pg() else "?"
        rows = c.execute(
            "SELECT post_id FROM post_store "
            "WHERE created_utc >= " + ph + " AND created_utc < " + ph + " "
            "  AND COALESCE(heat_ok_at, 0) = 0 "
            "  AND COALESCE(heat_refresh_n, 0) < " + ph + " "
            "ORDER BY created_utc ASC LIMIT " + ph,
            (lo, hi, max(1, int(max_attempt)), lim)).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]
    except Exception:  # noqa: BLE001 — 读不到就当没有待刷, 不阻塞别的腿
        return []
    finally:
        c.close()


def heat_candidates(limit: int = 100, window_days: int = 90,
                    max_refresh: int = 4, min_gap: int = 1800,
                    subs: list[str] | None = None, top_k: int = HEAT_TOP_K,
                    recent_days: int = HEAT_RECENT_DAYS,
                    old_cap: int = 1) -> list[str]:
    """挑选**该刷新热度**的 post_id (2026-10-18 B, 晚间改为**按可见度** = 方案 A)。

    ## 为什么不再按"最新"挑（旧口径的两个致命问题）

    旧排序是 `heat_refresh_n ASC, heat_refreshed_at ASC, created_utc DESC`。冷启动时
    所有候选在前两列上并列，于是每轮实际选中的是**全局最新的 100 条**。生产实测：
    400 条刷新全部落在帖龄 0-2 小时、只覆盖 77/215 个活跃 sub。而用户看的是
    `sort=score` 的榜头 —— 那些帖永远排在"最新 100 条"之后才轮到。净效果是
    **榜头的 `heat_age_h` 恒为 null，刷新预算花在没人看的帖上**。

    ## 现在的排序（按可见度）

    1. **池**：活跃 sub x `window_days`（默认 90 = 榜的默认窗口）
    2. **排名**：每个 sub 内按 `score DESC, comments DESC, created_utc DESC` 算 `rn`
    3. **只取 `rn <= top_k`** —— 这些才是"可能上榜、会被人看到"的帖
    4. **轮转键**：`heat_refresh_n ASC, rn ASC, created_utc DESC`

    轮转键里 `rn` 排在时间之前，效果是**按名次横扫**：先刷完所有 sub 的 #1
    （215 条 ≈ 2 轮），再刷所有 #2 …… 所以"每个社区的那一条头名帖"在**第一小时内**
    就被修正，而那正是用户第一眼看到的数字。

    ## 次数上限按帖龄分两档（A 的第二个要点）

    旧口径一律 4 次，但**老帖的赞数早已定型**，刷 4 次是纯浪费；而它们的首次快照
    往往是"幼年值"（帖刚发几小时就被抓，赞数还没涨起来），错得最离谱 —— 生产实测
    r/indiehackers 90 天最高赞只有 51、r/NoStupidQuestions 全库最高 2，都是幼年快照。
    所以：

    | 帖龄 | 上限 | 理由 |
    |---|---|---|
    | <= recent_days（默认 14） | `max_refresh`（4） | 还在涨赞，要跟踪 |
    | > recent_days | `old_cap`（1） | 一次读数就能永久修正，之后不再碰 |

    只读一次就把"永远偏低的榜首"修好 —— 这是本方案里性价比最高的一笔。

    ## 落选条件（写放大预算）

    · `created_utc < now - window_days`（窗口外的老帖不刷）
    · 次数已达上限（见上表）
    · 同一条帖距上次**尝试**不足 `min_gap` 秒（防抖）

    代价实测（生产 1.18M 行 / 327k 行在池内）：**0.8 秒/轮**，30 分钟一次的调度腿可承受。
    """
    try:
        lim = max(1, min(int(limit or 100), 500))
    except (TypeError, ValueError):
        lim = 100
    try:
        wd = max(1, min(int(window_days or 90), 3650))
    except (TypeError, ValueError):
        wd = 90
    try:
        mx = max(1, int(max_refresh or 4))
    except (TypeError, ValueError):
        mx = 4
    try:
        gap = max(60, int(min_gap or 1800))
    except (TypeError, ValueError):
        gap = 1800
    try:
        tk = max(1, min(int(top_k or HEAT_TOP_K), 500))
    except (TypeError, ValueError):
        tk = HEAT_TOP_K
    try:
        rd = max(0, min(int(recent_days if recent_days is not None
                            else HEAT_RECENT_DAYS), 3650))
    except (TypeError, ValueError):
        rd = HEAT_RECENT_DAYS
    try:
        oc = max(1, int(old_cap or 1))
    except (TypeError, ValueError):
        oc = 1

    scope = [norm_sub(s).lower() for s in (subs or []) if norm_sub(s)]
    if not scope:
        return []

    now = int(time.time())
    ph = "%s" if is_pg() else "?"
    marks = ",".join([ph] * len(scope))
    # 排名在**整个池内**算（不预先按刷新状态过滤），这样 rn 的口径稳定 ——
    # 否则被刷过的帖退出候选后名次会整体前移，横扫顺序就乱了。
    # COALESCE 包住每个排序键: PG 的 DESC 默认 NULLS FIRST、SQLite 把 NULL 当最小值，
    # 两边语义相反 —— 显式兜底才能让同一段 SQL 在两种库上排出一致结果。
    sql = (
        "WITH ranked AS ("
        "  SELECT post_id,"
        "         COALESCE(heat_refresh_n, 0) AS n,"
        "         COALESCE(heat_refreshed_at, 0) AS ts,"
        "         COALESCE(created_utc, 0) AS cu,"
        "         ROW_NUMBER() OVER (PARTITION BY LOWER(sub)"
        "                            ORDER BY COALESCE(score, 0) DESC,"
        "                                     COALESCE(comments_count, 0) DESC,"
        "                                     COALESCE(created_utc, 0) DESC) AS rn"
        "  FROM post_store"
        f"  WHERE created_utc >= {ph} AND LOWER(sub) IN ({marks})"
        ") SELECT post_id FROM ranked"
        f" WHERE rn <= {ph}"
        f"   AND n < (CASE WHEN cu >= {ph} THEN {ph} ELSE {ph} END)"
        f"   AND ts <= {ph}"
        " ORDER BY n ASC, rn ASC, cu DESC"
        f" LIMIT {ph}")
    args: list = ([now - wd * 86400] + scope
                  + [tk, now - rd * 86400, mx, oc, now - gap, lim])
    c = _conn()
    try:
        rows = c.execute(sql, tuple(args)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        pid = (dict(r).get("post_id") if isinstance(r, dict) else r[0]) if r else ""
        if pid:
            out.append(str(pid))
    return out


def apply_heat_refresh(rows: list[tuple], now: int | None = None) -> dict:
    """回写热度 (2026-10-18 B)。`rows` = [(post_id, score|None, comments|None), ...]。

    返回 `{"ok": 成功读数条数, "miss": 档案查不到的条数, "updated": 总条数}`。

    **成功读数与"尝试"必须分开记**（2026-10-18 晚修）：
      · 成功 → 写 `score` / `comments_count` / `heat_refreshed_at` / `heat_refresh_n+1`
        **和 `heat_ok_at`**
      · 查不到 → **只推 `heat_refreshed_at` 与 `heat_refresh_n`，不碰 `heat_ok_at`**

    为什么要这三分：`heat_refreshed_at` 兼作同帖防抖（不推就会每轮重复选中、白吃预算），
    但读面的 `heat_age_h` 必须反映**真的读过没有**。两者混成一列时，一条"其实从没读到"
    的帖会声称"0.5 小时前刷过" —— 客户 §5.2 正是照这个假象误判成"首次抓取被标成刷新"。
    现在 `heat_age_h` 只认 `heat_ok_at`，null 就真的表示"我们没有任何读数，这是首次快照"。

    只改热度相关的列（不碰 title/body/FTS — 正文与全文索引都不受刷新影响）。
    """
    if not rows:
        return {"ok": 0, "miss": 0, "updated": 0}
    ts = int(now or time.time())
    hit, miss = [], []
    for r in rows:
        pid = str(r[0] or "")
        if not pid:
            continue
        if r[1] is None:
            miss.append((ts, pid))
        else:
            hit.append((int(r[1]), int(r[2] or 0), ts, ts, pid))
    c = _conn()
    try:
        if hit:
            c.executemany(
                "UPDATE post_store SET score=?, comments_count=?, heat_refreshed_at=?, "
                "heat_ok_at=?, heat_refresh_n=COALESCE(heat_refresh_n, 0)+1 "
                "WHERE post_id=?", hit)
        if miss:
            c.executemany(
                "UPDATE post_store SET heat_refreshed_at=?, "
                "heat_refresh_n=COALESCE(heat_refresh_n, 0)+1 WHERE post_id=?", miss)
        c.commit()
    finally:
        c.close()
    return {"ok": len(hit), "miss": len(miss), "updated": len(hit) + len(miss)}


def clean_author(a) -> str:
    """作者名清洗 (2026-10-18, 客户实测 `u/HopefulBread5119 Score: 803`)。

    污染源是早期 V1 collector 的正则把 "Score: N" 一起吃进了作者名 (线上实测 189 行)。
    在**读面**统一清洗: 写面不动 (那是历史数据, collector 已随 V1 退役), 新数据不会再脏。
    不修这个, 任何拿 author 做去重/查评论者画像的调用方都得自己兜底。
    """
    s = str(a or "").strip()
    if not s:
        return ""
    s = re.sub(r"\s+(?:Score|Comments)\s*:.*$", "", s, flags=re.I)
    return s.split()[0] if s.split() else ""


def strip_html(text: str) -> str:
    """正文去 HTML 标签 + 反转义实体 (客户验收标准 3: 不许有 `<p>` / `&amp;` 残留)。

    只做**展示前**的轻量清洗, 不改库里原文 (原文是语料, 匹配/提炼还要用)。
    """
    if not text:
        return ""
    s = re.sub(r"(?is)<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>", "", text)
    s = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", s)
    s = re.sub(r"(?i)</\s*(p|div|li|h[1-6]|blockquote)\s*>", "\n\n", s)
    s = re.sub(r"(?s)<[^>]{1,2000}>", "", s)
    return html.unescape(s)


def shape_body(raw, url: str = "", max_chars: int = 4000) -> dict:
    """正文 → `{body, body_len, body_truncated, body_status}` (客户验收标准 1-4)。

    body_status:
      · `ok`        —— 有正文
      · `removed`   —— 版主移除 (Reddit 只留 "[removed]")
      · `deleted`   —— 作者删除 ("[deleted]")
      · `link_only` —— 正文为空且是外链帖 (纯链接帖, 没有可读正文)
      · `missing`   —— 正文为空且看不出类型 (极少)

    `body` 用 **null** 表示"没有正文", 不用空字符串冒充 —— 空字符串会让调用方
    以为"读到了但内容为空", 两种语义必须分开。
    """
    txt = (raw or "").strip()
    try:
        mb = max(1, min(int(max_chars or 4000), TOP_POSTS_BODY_MAX))
    except (TypeError, ValueError):
        mb = 4000
    if not txt:
        link = bool(url) and "/comments/" not in str(url)
        return {"body": None, "body_len": 0, "body_truncated": False,
                "body_status": "link_only" if link else "missing"}
    low = txt.lower()
    if low.startswith("[removed") or low == "[removed]":
        return {"body": None, "body_len": len(txt), "body_truncated": False,
                "body_status": "removed"}
    if low.startswith("[deleted") or low == "[deleted]":
        return {"body": None, "body_len": len(txt), "body_truncated": False,
                "body_status": "deleted"}
    clean = strip_html(txt)
    n = len(clean)
    return {"body": clean[:mb], "body_len": n, "body_truncated": n > mb,
            "body_status": "ok"}


def post_body(post_id: str, sub: str = "", max_chars: int = 8000) -> dict:
    """单条帖正文 (2026-10-18, 客户需求: 榜上选中的帖要能精确补读正文)。

    为什么不复用 `vibe_sub_corpus`: 它的 cursor 是 `(created_utc, post_id)` **开区间**,
    语义是"从这一页之后继续翻", 不是"定位到某一条" —— 拿时间戳算 cursor 去撞目标帖
    是概率性的, 不能写进自动化流程。按 id 精确取才是对的。
    """
    pid = str(post_id or "").strip()
    if not pid:
        return {"error": "post_id 不能为空"}
    ph = "%s" if is_pg() else "?"
    args: list = [pid]
    where = f"post_id = {ph}"
    if sub:
        where += f" AND LOWER(sub) = LOWER({ph})"
        args.append(norm_sub(sub))
    c = _conn()
    try:
        r = c.execute(
            f"SELECT post_id, sub, title, author, url, score, comments_count, "
            f"created_utc, fetched_at, body FROM post_store WHERE {where}", tuple(args)
        ).fetchone()
    finally:
        c.close()
    if not r:
        return {"error": "没有这条帖" + (f" (或不属于 r/{norm_sub(sub)})" if sub else ""),
                "post_id": pid}
    d = dict(zip(("post_id", "sub", "title", "author", "url", "score", "comments_count",
                  "created_utc", "fetched_at", "body"), r)) if not isinstance(r, dict) else dict(r)
    cu = int(d.get("created_utc") or 0)
    out = {"post_id": str(d.get("post_id") or ""), "sub": str(d.get("sub") or ""),
           "title": str(d.get("title") or ""), "author": clean_author(d.get("author")),
           "url": str(d.get("url") or ""), "score": int(d.get("score") or 0),
           "comments": int(d.get("comments_count") or 0), "created_utc": cu,
           "age_h": round((time.time() - cu) / 3600.0, 1) if cu > 0 else None}
    out.update(shape_body(d.get("body"), d.get("url") or "", max_chars))
    return out


def top_posts(sub: str, window_days: int = 90, limit: int = 20,
              sort: str = "score", offset: int = 0,
              include_body: bool = False, body_max_chars: int = 4000) -> dict:
    """某 sub 的**热帖榜** (2026-10-18): 按我们在 post_store 里记的 Reddit 赞数排。

    存在由来 (客户实测): "vibedollar 拉不到某个 sub 的热帖榜"。其实赞数一直在库里
    (`post_store.score` ← ArcticShift 的 `score`), 只是从来没有"按 sub 排榜"的读面 ——
    之前只有养号用的 `vibe_warmup_threads`(按评论数、且被养号订阅门控)。

    **职责边界 (2026-10-18 owner 定调)**: 服务端**只排序、只返回**; **取多少由调用方决定**
    (`limit` 给多少返回多少, 上限 1000 只是防一次拉爆内存的安全阀; 要更深用 `offset` 翻)。
    回执给 `total_in_window` / `has_more`, 让调用方自己决定读到第几条。

    ⚠️ **热度口径 (2026-10-18 晚改诚实版)**: `score` / `comments` 是 Reddit 档案的
    **首次抓取快照** —— `upsert_posts` 用 `INSERT OR IGNORE`, 抓到之后不再更新。
    服务端会用**有限的后台预算**刷新其中一部分, 而且**按榜上名次挑**(每个活跃社区的前
    若干名先刷, 见 `heat_candidates`), 所以**榜头的数比榜尾准**。
    每行 `heat_age_h` = 这条帖的赞数**多久前真的读到过** (`null` = 一次都没读到 = 首次快照);
    `heat_attempts > 0` 而 `heat_age_h = null` = 试过但档案里查不到这条帖。
    (旧文案写 "14 天内最多 4 次", 那是**设计上限**, 在 25k 帖/天的入库量下对 99.8% 的帖
    不成立 —— 已改掉, 不再拿设计上限当承诺。)
    它是历史热度、不是实时榜; 也**不是**系统相关度分 (那在 `lead_pool.score`)。
    要**现在**就准的数, 走 `vibe_sub_top_posts(refresh=true)` (按需刷这次榜的前 N 条)。
    ⚠️ `window_days` 小于 90 时, 新帖的赞数还没涨起来 (首次抓取就冻结),
    榜首会显得很低 —— 想看"这个社区的天花板"用 90 / 0。

    sort: score(赞数, 默认) / comments(评论数) / new(时间倒序)。
    window_days=0 = 不限时间。include_body=true 时每条带正文 (含 body_status 等元数据)。
    """
    s = norm_sub(sub)
    if not s:
        return {"error": "sub 不能为空"}
    sort = (sort or "score").strip().lower()
    if sort not in ("score", "comments", "new"):
        return {"error": "sort 只能是 score / comments / new"}
    try:
        want = int(limit or 20)
    except (TypeError, ValueError):
        want = 20
    lim = max(1, min(want, TOP_POSTS_MAX_LIMIT))
    try:
        off = max(0, int(offset or 0))
    except (TypeError, ValueError):
        off = 0
    try:
        wd = int(window_days if window_days is not None else 90)
    except (TypeError, ValueError):
        wd = 90
    wd = max(0, min(wd, 3650))
    try:
        mb = max(1, min(int(body_max_chars or 4000), TOP_POSTS_BODY_MAX))
    except (TypeError, ValueError):
        mb = 4000

    order = {
        "score": "score DESC, comments_count DESC, created_utc DESC",
        "comments": "comments_count DESC, score DESC, created_utc DESC",
        "new": "created_utc DESC",
    }[sort]

    now = int(time.time())
    cutoff = (now - wd * 86400) if wd else 0
    ph = "%s" if is_pg() else "?"
    names = ["post_id", "sub", "title", "author", "url", "score",
             "comments_count", "created_utc", "fetched_at",
             "heat_refreshed_at", "heat_ok_at", "heat_refresh_n"]
    if include_body:
        names.append("body")
    args: list = [s]
    where = [f"LOWER(sub) = LOWER({ph})"]
    if cutoff:
        where.append(f"created_utc >= {ph}")
        args.append(cutoff)
    w = " AND ".join(where)

    c = _conn()
    try:
        # 同一 sub 的语料体量 / 最新时间 / 无时间戳行 —— 让调用方知道这个榜的"底"有多厚
        st = c.execute(
            "SELECT COUNT(*), MAX(created_utc), "
            "SUM(CASE WHEN created_utc IS NULL OR created_utc <= 0 THEN 1 ELSE 0 END) "
            f"FROM post_store WHERE LOWER(sub) = LOWER({ph})", (s,)).fetchone()
        all_n = int(st[0] or 0)
        newest = int(st[1] or 0)
        undated = int(st[2] or 0)
        # 窗口内总条数 = 调用方"最多能读多少" (服务端不替它决定)
        win_n = int(c.execute(f"SELECT COUNT(*) FROM post_store WHERE {w}",
                              tuple(args)).fetchone()[0] or 0)
        rows = c.execute(
            f"SELECT {', '.join(names)} FROM post_store WHERE {w} "
            f"ORDER BY {order} LIMIT {ph} OFFSET {ph}", tuple(args + [lim, off])).fetchall()
    finally:
        c.close()

    items = []
    for r in rows:
        try:
            d = dict(r)
        except (TypeError, ValueError):
            d = dict(zip(names, r))
        cu = int(d.get("created_utc") or 0)
        # 2026-10-18 晚: heat_age_h 只认**成功读数**时刻 (heat_ok_at)。
        # 之前用 heat_refreshed_at（尝试时刻）→ 档案里查不到的帖也会显示"刚刷过"，
        # 客户端据此误判成"首次抓取被标成刷新"（客户 §5.2）。
        ho = int(d.get("heat_ok_at") or 0)
        hn = int(d.get("heat_refresh_n") or 0)
        it = {
            "post_id": str(d.get("post_id") or ""),
            "title": str(d.get("title") or "")[:300],
            "author": clean_author(d.get("author")),
            "url": str(d.get("url") or ""),
            "score": int(d.get("score") or 0),
            "comments": int(d.get("comments_count") or 0),
            "created_utc": cu,
            "age_h": round((now - cu) / 3600.0, 1) if cu > 0 else None,
            "seen_at": str(d.get("fetched_at") or ""),
            # 赞数多久前**真的读到过** (null = 一次都没读到 = 仍是首次入库快照)
            "heat_age_h": round((now - ho) / 3600.0, 1) if ho > 0 else None,
            # 尝试过几次。heat_age_h=null 且 heat_attempts>0 = 试过但档案里没有这条帖
            "heat_attempts": hn,
        }
        if include_body:
            it.update(shape_body(d.get("body"), it["url"], mb))
        items.append(it)
    return {
        "sub": s, "window_days": wd, "sort": sort,
        "offset": off, "returned": len(items),
        "requested_limit": want, "limit_applied": lim, "limit_clamped": bool(want > lim),
        "total_in_window": win_n, "has_more": (off + len(items)) < win_n,
        "corpus_posts": all_n, "undated_posts": undated, "newest_utc": newest,
        "include_body": bool(include_body),
        "items": items,
        "note": ("服务端只做排序, **取多少由你决定** (limit 直接生效; 上限 1000 只是防拉爆, "
                 "要更深用 offset 翻; total_in_window 是窗口内可用总量)。"
                 "score/comments 来自 Reddit 档案的**首次抓取快照**; 服务端会用有限的后台预算"
                 "刷新其中一部分 —— **按榜上名次挑**(每个社区的前若干名先刷), 所以"
                 "榜头的数比榜尾准。每行 heat_age_h = 赞数多久前真的读到过 (null = 从没读到过, "
                 "值仍是首次快照); heat_attempts>0 而 heat_age_h=null = 试过但档案里查不到这条帖。"
                 "要**现在**就准数请传 refresh=true。"
                 "属历史热度, 不是实时榜; 系统相关度分是另一个字段 (vibe_leads 的 score)。"
                 + (" 正文已去 HTML/转义; body=null 表示没有正文 (看 body_status: "
                    "removed/deleted/link_only/missing)。" if include_body else "")),
    }


def desc_short(text, limit: int = 300) -> str:
    """简介压成一行 (2026-09-11 C1): 去换行 + 截断 — 给 agent/app 展示用。"""
    if not text:
        return ""
    s = " ".join(str(text).split())
    return s[:limit] + ("…" if len(s) > limit else "")


def catalog_search(terms: list[str], limit: int = 15) -> list[dict]:
    """B3 订阅匹配: 产品实义词 → catalog name/简介 LOWER LIKE 子串匹配。
    跨 SQLite/PG 可移植 (LOWER LIKE — 不依赖 ILIKE)。排名: 命中词数 >
    活跃用户 > 订阅数 (需求信号社区优先)。返回 {sub, subscribers,
    active_users, num_posts, description, matched}。"""
    terms = [str(t).strip().lower() for t in terms
             if t and len(str(t).strip()) >= 3]
    if not terms:
        return []
    c = _conn()
    try:
        # 逐词独立查询 → 内存并集 (避免 OR LIKE 组合的索引劣势 —
        # catalog 量级 ≤ 数万 — 低频 (订阅发现) 可接受)
        out: dict[str, dict] = {}
        for t in terms:
            pat = f"%{t}%"
            conds = "LOWER(display_name) LIKE ? OR LOWER(public_description) LIKE ?"
            rows = c.execute(
                "SELECT display_name, subscribers, active_users, num_posts, "
                "over18, public_description FROM sub_catalog "
                f"WHERE ({conds}) AND over18 = 0 AND length(public_description) > 0 "
                "ORDER BY subscribers DESC LIMIT ?",
                (pat, pat, int(limit))).fetchall()
            for r in rows:
                s = str(r[0])
                if s in CATALOG_BLOCK:
                    continue
                e = out.setdefault(s, {"sub": s, "matched": 0,
                                       "subscribers": int(r[1] or 0),
                                       "active_users": int(r[2] if r[2] is not None else -1),
                                       "num_posts": int(r[3] or 0)})
                # 2026-09-11 (C1): 简介必须带出去 —— 之前 SELECT 了
                # public_description 却没放进返回 (app/agent 拿不到, 无法"按介绍搜")
                if e.get("description") is None:
                    e["description"] = desc_short(r[5])
                e["matched"] += 1
        ranked = sorted(out.values(),
                        key=lambda x: (-x["matched"], -max(x["active_users"], 0),
                                       -x["subscribers"]))
        return ranked[:limit]
    finally:
        c.close()


def catalog_mark_fetched(name: str, posts_90d: int, *,
                         posts_7d: int | None = None,
                         comments_7d: int | None = None,
                         comments_90d: int | None = None) -> None:
    """试拉验证回填 (sub_catalog.py --verify / C2 — fetched/posts_90d + P0-3 三量纲)。

    2026-09-12: 顺带更新 updated_at —— 巡检要靠它判"体检是否还在推进"
    (原先只写 fetched/posts_90d, updated_at 恒停在 09-09, 停滞判据没有依据)。
    2026-09-17 (P0-3): 增加 posts_7d / comments_7d / comments_90d (可选关键字参数)。
      后两个是**评论量纲**, 由同一次请求的每帖 num_comments 求和外推 —— 零额外请求。
      不传 = 不写那几列 (老调用方行为不变)。
    """
    sets = ["fetched=1", "posts_90d=?", "updated_at=?"]
    args: list = [int(posts_90d), time.strftime("%Y-%m-%d %H:%M:%S")]
    for _col, _val in (("posts_7d", posts_7d), ("comments_7d", comments_7d),
                       ("comments_90d", comments_90d)):
        if _val is not None:
            sets.append(f"{_col}=?")
            args.append(int(_val))
    args.append(name)
    c = _conn()
    try:
        c.execute(f"UPDATE sub_catalog SET {', '.join(sets)} WHERE display_name=?",
                  tuple(args))
        c.commit()
    finally:
        c.close()


def catalog_fill_comment_dims(name: str, comments_7d: int | None,
                              comments_90d: int | None, conn=None) -> bool:
    """**只填缺的**评论量纲 (B1, 2026-09-17; owner 同意吞吐稿 §4-B1)。

    为什么: P0-3 把 `comments_90d < 0` 加进 C2 的 PENDING → 存量 **5.98 万行**要再量一遍
    (5.98 万请求只为拿一个数字)。而**任何取货腿**拿到的回包本来就带 num_comments →
    顺手用同一套公式算出来写回去, 那批重测请求就自动越来越少。

    ⚠️ 口径: 调用方用 `backfill_sub_catalog.estimate_dimensions` 的**同一套公式**
       (窗口求和 × 外推), 不许另写一套;
    ⚠️ **只在 comments_90d 为空/负数时写, 绝不覆盖已有值** —— 取货样本比 C2 的"单页 100 帖"
       更零碎, 覆盖会污染已量体的行 (P1-2 的评论目标直接吃这个值)。
    返回 True = 真写了 (调用方可用于统计)。
    """
    if comments_90d is None or int(comments_90d) < 0:
        return False
    c = conn if conn is not None else _conn()   # conn 可注入 → sqlite 纯测试
    try:
        cur = c.execute(
            "UPDATE sub_catalog SET comments_7d=?, comments_90d=?, updated_at=? "
            "WHERE display_name=? AND (comments_90d IS NULL OR comments_90d < 0)",
            (int(comments_7d if comments_7d is not None else -1), int(comments_90d),
             time.strftime("%Y-%m-%d %H:%M:%S"), str(name)))
        c.commit()
        return bool(getattr(cur, "rowcount", 0) and cur.rowcount > 0)
    finally:
        if conn is None:
            c.close()


def catalog_list(kw: str = "", top: int = 0) -> list[dict]:
    """目录浏览 (sub_catalog.py --list/--top — topic_kw 标注过滤可选)。"""
    c = _conn()
    try:
        sql = ("SELECT display_name, subscribers, topic_kw, topic_score, "
               "fetched, posts_90d, num_posts FROM sub_catalog")
        args: list = []
        if kw:
            sql += " WHERE topic_kw = ?"
            args.append(kw)
        sql += " ORDER BY topic_score DESC, subscribers DESC"
        if top:
            sql += f" LIMIT {int(top)}"
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def reserve_sync() -> dict:
    """8h 储备分层巡检 (v2.2, 2026-09-09 — docs/sub-anchor-search-redesign
    §3.1.4/§3.1.5/§5.1①): **价值口径 = 评分相关 delivered** (用户定调)。

    输入面 = 当前在池 sub (sub_monitor active) — 池成员由 agent 驱动
    (清单取货 ensure_sub / 评分 relevant), reserve **不再**按 raw 命中自动
    ensure 新 sub, **不再**热度腿广拉 (S1 退役 — catalog_top_heat 弃用)。
    reserve 职责 = 对在池 sub 按 delivered 分存留层:

      deep (90d): 累计 delivered ≥ DEEP_DELIVERED(10) — 稳定交付, 90d 历史
      high      : 近 7d delivered ≥1 (Q3 轻验证) — 高频增量 (7d + SHALLOW_KEEP_TOP 存留)
      low       : 池内其余 (清单引用试货/无近期交付) — 低频 (7d + SHALLOW_KEEP_TOP 存留)

    + 升 deep → 触发 90d 深补拉 (帖+评, 取货队列, sub_pull.enqueue days=90);
    + low 且 30d 无清单引用且无 delivered → 退池 (retire);
    + 出池 sub 的 reserve 行 prune。
    帖+评 cleanup 按 tier 分窗 (cleanup_expired/cleanup_comments 读 tier)。

    返回 {deep_n, high_n, low_n, upgraded, downgraded, deep_backfill,
          low_retired, pruned, pruned_n}。"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    c = _conn()
    try:
        # ── v2.2 (2026-09-09): delivered 分层 — 输入面 = 当前在池 sub ──
        # 池成员由 agent 驱动 (清单取货 ensure_sub / 评分 relevant), reserve
        # 不再按 raw 命中自动 ensure 新 sub / 不再升降 (热度腿已退役 S1)。
        # reserve 职责: 对在池 sub 按评分相关 (delivered) 分存留层。
        pool = {str(r[0]): str(r[0]) for r in c.execute(
            "SELECT sub FROM sub_monitor WHERE status='active'").fetchall()}
        pool_low = {s.lower(): s for s in pool}
        # ① delivered 统计 (帖+评论线索同表, 价值口径 — 用户定调)
        d7_cut = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(int(time.time()) - 7 * 86400))
        del_all: dict[str, int] = {}
        del_7d: dict[str, int] = {}
        for subreddit, n in c.execute(
                "SELECT subreddit, COUNT(*) FROM lead_pool "
                "WHERE status='delivered' AND subreddit != '' "
                "GROUP BY subreddit").fetchall():
            del_all[str(subreddit).lower()] = int(n)
        for subreddit, n in c.execute(
                "SELECT subreddit, COUNT(*) FROM lead_pool "
                "WHERE status='delivered' AND subreddit != '' AND delivered_at >= ? "
                "GROUP BY subreddit", (d7_cut,)).fetchall():
            del_7d[str(subreddit).lower()] = int(n)
        # ② 分层 (按 pool 原名; 统计按 lower 匹配 — 大小写容错)
        tiers: dict[str, str] = {}          # sub(原名) → tier
        hit_d: dict[str, int] = {}
        hit_7: dict[str, int] = {}
        for orig in pool.values():
            k = orig.lower()
            d_all = del_all.get(k, 0)
            d7 = del_7d.get(k, 0)
            hit_d[orig] = d_all
            hit_7[orig] = d7
            if d_all >= DEEP_DELIVERED:
                tiers[orig] = "deep"
            elif d7 >= HIGH_DELIVERED_7D:
                tiers[orig] = "high"
            else:
                tiers[orig] = "low"
        # ③ 现有 reserve 对照 (升降级/保留记录)
        prev_map = {str(r[0]): str(r[1]) for r in c.execute(
            "SELECT sub, tier FROM sub_reserve").fetchall()}
        upgraded: list[str] = []
        downgraded: list[str] = []
        deep_promoted: list[str] = []
        # ④ 落库 (deep/high/low — 复用 hit_products=delivered_all,
        #    pooled_posts=delivered_7d, heat_posts=0 避免 schema 迁移)
        for orig, tier in tiers.items():
            prev = prev_map.get(orig)
            if prev != tier:
                if prev in ("high", "low") and tier == "deep":
                    upgraded.append(orig)
                    deep_promoted.append(orig)
                elif prev == "deep" and tier in ("high", "low"):
                    downgraded.append(orig)
            c.execute(
                "INSERT INTO sub_reserve (sub, tier, hit_products, pooled_posts, "
                "heat_posts, updated_at) VALUES (?,?,?,?,0,?) "
                "ON CONFLICT(sub) DO UPDATE SET tier=?, hit_products=?, "
                "pooled_posts=?, updated_at=?",
                (orig, tier, hit_d[orig], hit_7[orig], now,
                 tier, hit_d[orig], hit_7[orig], now))
        c.commit()
        # ⑤ 出池 sub 的 reserve 行删除 (prune — 池成员 agent 驱动后不再有
        #    服务器自动注册; 残留行对应已出池 sub → 清理防 tick 误读)
        pruned: list[str] = []
        try:
            gone = [s for s in prev_map if s not in pool]
            if gone:
                marks = ",".join("?" * len(gone))
                c.execute(f"DELETE FROM sub_reserve WHERE sub IN ({marks})", gone)
                c.commit()
                pruned = gone
        except Exception as _pe:  # noqa: BLE001
            pass
        # ⑥ 深补拉: 升 deep 且语料不足 ~60d 才补 90d (帖+评, 取货队列低优先级)
        #   守卫: 该 sub 已有 ≥60d 老帖 (tick 增量积累够深) → 跳过 (防对厚
        #   语料 sub 重复深拉; 现 raw-deep 742 大多已有 90d, 迁移期不误补)。
        deep_backfill: list[str] = []
        try:
            from vibedollar_v2.pipeline import sub_pull
            _deep_ok_cut = int(time.time()) - 60 * 86400
            for s in deep_promoted:
                try:
                    # 2026-09-16: 改走 post_sub_utc_bound (大小写安全) —— 原精确
                    # sub=? 对小写状态名 (saas/seo/…) 恒 NULL → 守卫失效 →
                    # 明明已有 60d 语料仍被排一次 90d 深拉 (帖+评两通道白烧额度)。
                    _mn = post_sub_utc_bound(c, s, "min")
                    if _mn and int(_mn) < _deep_ok_cut:
                        continue  # 已有 ≥60d 语料 — 不补
                except Exception:  # noqa: BLE001
                    pass
                r = sub_pull.enqueue_bulk_pull(s, req_sub_id=0, days=90)
                if r.get("queued"):
                    deep_backfill.append(s)
        except Exception as _bf:  # noqa: BLE001
            pass
        # ⑦ LOW 退池候选 (2026-09-09: 只收集不执行 — retire 延到步骤 4,
        #    等 agent 清单机制全面接管后由一次性迁移执行; 现 raw 匹配仍在跑,
        #    提前 retire 会砍掉其语料。候选 = low 且 30d 无清单引用无 delivered)
        low_candidates: list[str] = []
        try:
            for orig, tier in tiers.items():
                if tier != "low":
                    continue
                ref = c.execute(
                    "SELECT 1 FROM product_sub_list WHERE sub_id IN "
                    "(SELECT id FROM product_subs WHERE status='active') "
                    "AND LOWER(sub)=LOWER(?) LIMIT 1", (orig,)).fetchone()
                if ref:
                    continue  # 仍被某订阅清单引用 (试货中) — 保留
                if del_7d.get(orig.lower(), 0) > 0:
                    continue
                low_candidates.append(orig)
        except Exception as _lc:  # noqa: BLE001
            pass
        _deep_n = sum(1 for t in tiers.values() if t == "deep")
        _high_n = sum(1 for t in tiers.values() if t == "high")
        _low_n = sum(1 for t in tiers.values() if t == "low")
        return {"deep_n": _deep_n,
                "high_n": _high_n, "low_n": _low_n,
                "shallow_n": _high_n + _low_n,   # 兼容旧打点 (high+low = 非 deep)
                "upgraded": upgraded[:20], "downgraded": downgraded[:20],
                "deep_backfill": deep_backfill[:20],
                "low_retire_candidates": low_candidates[:30],
                "low_retire_candidates_n": len(low_candidates),
                "pruned": pruned[:20], "pruned_n": len(pruned)}
    finally:
        c.close()


def cleanup_comments(days: int = retention_window_days(DEEP_TIER)) -> int:
    """评论滚动清理 (R23 2026-08-26 → v2.2 口径 2026-09-09): 与帖子同 tier 分窗。

    - deep sub: 删 fetched_at >90 天 **或** 排名 > DEEP_KEEP_TOP(30000) (完整评论历史);
    - 非 deep (shallow/none): 删 fetched_at >30 天 **或** 排名 > **该 sub 的档位帽**
      (与帖**同一套**: >=100k 800 / 20k-100k 1500 / 其余 300 —— 2026-09-16 owner 定调
      "对齐 post 机制, 不许两套"; 目标侧同源见 shallow_pool_sweep._comment_target)
      (清理钟**刻意**建在 fetched_at 上而不是 created_utc —— 后者 6.6% 是 0,
       拿它判龄会把这些行算成"远古"或"未知"; fetched_at 是必然写入的到达时刻,
       且随插入单调递增。**读路径**要用评论时间时走 comment_ts_expr() 兜底,
       但**保留/清理**这条腿不改 (它是"我们持有这份数据多久"的钟, 不是评论时间)。)
  **2026-09-16 (owner 决策 P0-4)**: 与帖子同步改成「**上限**」语义 + 浅窗 7 → 30 天,
  结构化重排 SQL 到 _keep_rank_sql (帖/评同构, 免得两边再次漂移)。
  ✅ **2026-09-17 (P0-2, owner 已批)**: 评论交付保护**已加** —— 两条腿都带
  `AND NOT EXISTS (delivered_log d WHERE d.comment_id = cm.comment_id)` (走 P0-1 新增的
  `delivered_log.comment_id`; 列不存在则退化为原行为)。与帖同构: NOT EXISTS, 绝不 NOT IN。
    调用: run_daily 每日 (v3_scheduler L380 附近, cleanup_comments() 默认 90d
    → 现内部按 tier, days 参数保留兼容旧调用 = deep 窗口)。
    2026-09-13: 与 cleanup_expired 同批加固 — 分批提交 (进度持久) +
    LOWER(sub) 归一 (防大小写漂移把 deep sub 评论按 7 天误删) + advisory lock
    (详见 cleanup_expired docstring)。
    """
    cutoff_ts = int(time.time()) - days * 86400
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cutoff_ts))
    shallow_cutoff = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(int(time.time()) - retention_window_days("shallow") * 86400))
    c = _conn()
    try:
        if not _advisory_lock(c, _CLEANUP_LOCK_COMMENT):
            print("[post_store] cleanup_comments: 已有清理在进行 — 本次跳过")
            return 0
        ndeep = ("LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        # 不带别名的同义写法: 排名子查询里是**裸** comment_store, 不能用 cm. 前缀
        # (带上就会变成**跨层外部引用** → 子查询被逐外层行重算 = 4.5h DELETE 那类事故)
        deep = ("LOWER(sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        deep_c = ("LOWER(cm.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        ndeep_c = ("LOWER(cm.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')")
        # ── P0-2 (2026-09-17, owner 已批): 评论**交付保护** —— 与帖同构 ───────────
        #   帖那边早就有 `AND NOT EXISTS (delivered_log d WHERE d.post_id = p.post_id)`;
        #   评论侧此前**没有**, 于是"交付时用的那份正文"可能被下一轮清理删掉。
        #   现在: delivered_log.comment_id (P0-1 新增) 有值时, 该评论不参与清理。
        #   ⚠️ 与帖同一条纪律: 一律 `NOT EXISTS` 反连接, **绝不用 `NOT IN (子查询)`**
        #      (实测 NOT IN 会 Materialize 后逐外层行重扫 → 就是那次 4.5 小时 DELETE 的形态)。
        #   ⚠️ 列不存在 (老库未迁移) → 退化为原行为, 不让清理整体失败 (与帖同一写法)。
        _dlc = {r[1] for r in c.execute("PRAGMA table_info(delivered_log)").fetchall()}
        keep_c = (" AND NOT EXISTS (SELECT 1 FROM delivered_log d "
                  "WHERE d.comment_id = cm.comment_id AND COALESCE(d.comment_id,'') <> '')"
                  if "comment_id" in _dlc else "")
        _prepare_id_queue(c, "_expired_cids", "comment_id")
        started = time.time()   # 本轮起点 (预算含物化耗时)
        # 与帖同构: 上限语义 = 两条腿并集 (拆腿保 anti-join 计划, 见 _keep_rank_sql)
        #   (必须 NOT EXISTS — NOT IN(窗口子查询) 会退化成逐行重扫)
        _deep_rank = _keep_rank_sql("cm", "comment_store", "comment_id", "fetched_at", deep)
        # 非 deep: 与帖**同一套分档帽** (300/800/1500) —— 不再有"评论专属 3000"
        _ndeep_rank = _keep_rank_sql("cm", "comment_store", "comment_id", "fetched_at", ndeep,
                                     per_sub_cap=True)
        for _scope_c, _cut, _rank_sql, _top in (
                (deep_c, cutoff, _deep_rank, DEEP_KEEP_TOP),
                (ndeep_c, shallow_cutoff, _ndeep_rank, SHALLOW_KEEP_TOP)):
            # 腿①: 超窗 (deep: 90 天 / 非 deep: 30 天)
            c.execute(f"INSERT INTO _expired_cids (comment_id) SELECT cm.comment_id "
                      f"FROM comment_store cm WHERE cm.fetched_at < ? AND {_scope_c} "
                      f"{keep_c} "
                      f"ON CONFLICT DO NOTHING", (_cut,))
            # 腿②: 排名 > 上限 (deep: 30000 / 非 deep: 该 sub 的档位帽 300/800/1500)
            c.execute(f"INSERT INTO _expired_cids (comment_id) SELECT cm.comment_id "
                      f"FROM comment_store cm WHERE {_rank_sql} AND {_scope_c} "
                      f"{keep_c} "
                      f"ON CONFLICT DO NOTHING", (_top,))
        c.commit()
        n = _drain_id_queue(c, "_expired_cids", "comment_store",
                            col="comment_id", t_start=started)
        if n:
            try:
                c.execute("ANALYZE comment_store")
            except Exception as e:  # noqa: BLE001
                print(f"[post_store] comments ANALYZE 跳过 ({str(e)[:50]})")
        c.commit()
        return n
    finally:
        try:
            c.execute("SELECT pg_advisory_unlock_all()")
            c.commit()
        except Exception:
            pass
        c.close()


def rebuild_fts_daily() -> int:
    """2026-08-20 Review E2 修复: 每日无条件 FTS 全量重建 —
    覆盖崩溃窗口 (主表有帖 FTS 缺行 → 永不被匹配) 的残留不一致。
    8 万帖秒级, 每日 1 次成本可忽略。"""
    c = _conn()
    try:
        _rebuild_fts(c)
        c.commit()
        return c.execute("SELECT COUNT(*) FROM post_store").fetchone()[0]
    finally:
        c.close()


def count_posts() -> dict:
    """仓库状态。"""
    c = _conn()
    try:
        total = c.execute("SELECT COUNT(*) FROM post_store").fetchone()[0]
        by_sub = c.execute(
            "SELECT sub, COUNT(*) FROM post_store GROUP BY sub ORDER BY 2 DESC LIMIT 5").fetchall()
        return {"total": total, "top_subs": by_sub}
    finally:
        c.close()


def fts_match(query: str, sub: str | None = None,
              subs: list[str] | None = None,
              limit: int | None = None,
              mode: str = "loose") -> list[dict]:
    """FTS5 匹配 (v3.2: M4 产品侧匹配用)。sub 限定时加普通列过滤。
    subs (2026-09-09 v2.2 彻底锚点 Q1): 清单 sub 集合过滤 — 一次查询限定
    订阅清单内 (WHERE sub IN (...)); 与 sub 互斥 (subs 优先)。
    (2026-08-19 M4: 补 url 字段 — 缺 url 导致 lead_pool 空 url 撞 UNIQUE)
    2026-08-21 Review K2 修复: 含单引号词 (it's/don't) 导致 FTS5 语法错 →
    用双引号包裹为短语匹配 (FTS5 字符串字面量用双引号)
    2026-08-22 修复: 双引号=精确短语 (要求词连续), 帖子标题词常分散
    (formula ... in Excel) → 匹配 0。普通多词改空格 AND (FTS5 隐式 AND),
    仅含单引号词才包裹短语。
    2026-09-06 (管线质量闭环 B): mode 参数 — PG 用词距匹配收紧召回面。
      'phrase' = phraseto_tsquery (核心词必须在原文相邻 — Airbender 类
                 正文含单高频词不再命中; 355 实证: high+intent 分散即中)
      'loose'  = websearch_to_tsquery (现状 AND 放宽 — 兼容旧调用, 兜底层)
    2026-09-08 (匹配不漏 — 用户裁决): limit=None 返回全部命中 (无热度截断);
    调用方负责去重/防重 (scored_posts)。热度 (score) 与相关性无关, 匹配层
    不做热度截断 — 相关性判断归下游 LLM judge。
    2026-09-09 (职责边界): 以下分支为 [弃用] 热度排序残留 — phrase 模式 /
    SQLite 分支在传 limit 时仍 ORDER BY p.score (红迪热度)。当前无活调用以
    limit 截断匹配候选 (product_match limit=None 全召回); 保留仅兼容旧调用。
    新代码禁止传 limit 进匹配路径 — 截断由性能预算/水位承担, 排序不用热度。
    """
    # R35 (2026-08-27 V2 复兴阶段 1-a): PG 分支用 tsv @@ 替代 FTS5 —
    # 词驱动库内匹配恢复 (B1 废弃 → 恢复 — Plan C 打分主路径前置)。
    # 返回契约与 SQLite 分支一致 (post_id/sub/title/body/score/created_utc/url)。
    # 2026-09-08 (PG 原生收敛 — 用户裁决): 排序用 ts_rank (FTS 相关性:
    # 词频/覆盖度), 不用红迪热度 score (热度与相关性无关); 无 LIMIT =
    # 返回全部命中 (不漏), 相关性判断归下游 LLM judge。
    # 注意: SQL 字符串内不写注释 (R35 # 教训) — 注释放 Python。
    if is_pg():
        if mode == "phrase":
            # <-> 词距 2 (相邻±1) — 核心短语紧邻才算命中 (防单词误召回)
            _sql = ("SELECT p.post_id, p.sub, p.title, p.body, p.score, "
                    "p.created_utc, p.url FROM post_store p "
                    "WHERE p.tsv @@ phraseto_tsquery('english', %s)")
        else:
            _sql = ("SELECT p.post_id, p.sub, p.title, p.body, p.score, "
                    "p.created_utc, p.url, "
                    "ts_rank(p.tsv, websearch_to_tsquery('english', %s)) AS rel "
                    "FROM post_store p "
                    "WHERE p.tsv @@ websearch_to_tsquery('english', %s)")
        _args = [query] if mode == "phrase" else [query, query]
        if subs:
            marks = ",".join(["%s"] * len(subs))
            _sql += f" AND LOWER(p.sub) IN ({marks})"
            _args += [norm_sub(s).lower() for s in subs]
        elif sub:
            # 兼容带/不带 r/ 前缀 (anchor_subs 多来源格式不一)
            _sql += " AND p.sub = %s"
            _args.append(norm_sub(sub))
        if mode == "phrase":
            if limit is not None:
                _sql += " ORDER BY p.score DESC LIMIT %s"
                _args.append(limit)
        else:
            _sql += " ORDER BY rel DESC"   # FTS 相关性排序 (非热度)
            if limit is not None:
                _sql += " LIMIT %s"
                _args.append(limit)
        _c2 = _conn()
        try:
            rows = [dict(r) for r in _c2.execute(_sql, _args).fetchall()]
            for r in rows:
                r.pop("rel", None)
            return rows
        finally:
            _c2.close()
    if "'" in query:
        safe_q = '"' + query.replace('"', '""') + '"'
    else:
        safe_q = query
    c = _conn()
    try:
        sql = ("SELECT p.post_id, p.sub, p.title, p.body, p.score, p.created_utc, p.url "
               "FROM post_store_fts f JOIN post_store p ON p.rowid = f.rowid "
               "WHERE post_store_fts MATCH ?")
        args: list = [safe_q]
        if subs:
            marks = ",".join(["?"] * len(subs))
            sql += f" AND LOWER(p.sub) IN ({marks})"
            args += [norm_sub(s).lower() for s in subs]
        elif sub:
            sql += " AND p.sub = ?"
            args.append(norm_sub(sub))
        if limit is not None:
            sql += f" ORDER BY p.score DESC LIMIT {int(limit)}"
        return [dict(zip(["post_id", "sub", "title", "body", "score", "created_utc", "url"], r))
                for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def pull_sub(sub: str, provider, limit: int = 50, days: int = POST_WINDOW_DAYS,
             before: int | None = None, after: int | None = None,
             order: str = "desc") -> dict:
    """拉取一个 sub → 入库 (M1b)。返回 {fetched, new, ids, err?}。

    v5.0 (2026-08-20 增量水位): after=水位 → 只拉水位之后的新帖。
    order (2026-10-18 晚, 漏帖修复): 增量调用方**必须传 `asc`** —— 见
      `ArcticShiftProvider.fetch_subreddit_posts` 的 docstring: `desc` 取窗口内最新的
      limit 条 + 水位推进到最新 = 窗口超过 limit 时中间成片永久丢失。`asc` 取最老的
      limit 条, 水位只推进到"已连续覆盖的上界", 单调前进不跳跃。
      默认仍是 desc（保持既有冷启动/回填调用方的语义不变）。
    """
    t0 = time.time()
    try:
        posts = provider.fetch_subreddit_posts(sub, limit=limit, days=days,
                                               before=before, after_override=after,
                                               order=order)
    except Exception as e:  # noqa: BLE001
        return {"sub": sub, "fetched": 0, "new": 0, "ids": [], "err": str(e)[:80],
                "t": round(time.time() - t0, 1)}
    n = upsert_posts(posts)
    # R26 (2026-08-26): 移除冗余 cleanup_expired — R23 已每日接线
    # (run_daily -3.4b) — 此处每 60s 拉取调用 → 全表扫描 (created_utc
    # 非复合索引首列) — 每日 ~16 万次冗余扫描 (纯性能浪费)
    # v5.0 水位: 返回拉取数据中的最高 created_utc (即使 new=0,
    # 冷启动也有真实时间戳 — 避免 post_store 旧数据 created_utc=0 卡水位)
    max_utc = 0
    for p in posts:
        cu = int(p.get("created_utc") or 0)
        if cu > max_utc:
            max_utc = cu
    return {"sub": sub, "fetched": len(posts), "new": n,
            "ids": [_post_id(p) for p in posts], "max_utc": max_utc,
            "t": round(time.time() - t0, 1)}


def pull_comments_sub(sub: str, provider, limit: int = 50,
                      days: int = SHALLOW_WINDOW_DAYS,
                      after: int | None = None, order: str = "desc") -> dict:
    """**单页**评论拉取 → 入库 (2026-09-17 P1-1: 评论 tick 增量腿) —— 与 pull_sub 同构。

    - 冷启动 (after=None): 近 days 天首拉 (days 由调用方按 tier 传 30/90)
    - 增量 (after=水位): 只拉该时刻之后的评论
    - 返回 {sub, fetched, new, ids, max_utc, err?, t}; **max_utc 即使 new=0 也返回**
      (与本函数同族的 pull_sub 一样: 空页不该把水位卡住)
    - 水位口径: 只有 created_utc (评论里 78% 存量为 0, 但**新拉的都有**) — 调用方
      另存 `comment_pull_state.last_max_utc`, 见 sub_pull._comment_tick_one。
    - order (2026-10-18 晚): 增量调用方**必须传 `asc`** —— 见
      `fetch_subreddit_comments` 的 docstring (desc + 水位前进 = 中间成片丢失)。
      默认 desc 保持其他调用方语义不变。
    """
    t0 = time.time()
    try:
        comments = provider.fetch_subreddit_comments(sub, limit=limit, days=days,
                                                     after_override=after,
                                                     order=order)
    except Exception as e:  # noqa: BLE001
        return {"sub": sub, "fetched": 0, "new": 0, "ids": [], "err": str(e)[:80],
                "t": round(time.time() - t0, 1)}
    n = upsert_comments(comments)
    max_utc = 0
    for cm in comments:
        cu = int(cm.get("created_utc") or 0)
        if cu > max_utc:
            max_utc = cu
    return {"sub": sub, "fetched": len(comments), "new": n,
            "ids": [str(cm.get("comment_id") or "") for cm in comments],
            "max_utc": max_utc, "t": round(time.time() - t0, 1)}


# ── 评论/帖 URL 归一: **单一真源** (P3, 2026-09-18 owner 已拍板) ────────────────
# 问题 (证据: docs/e2e-product-flow-report-20260918.md P3):
#   ArcticShift 回包的 comment permalink 是**相对路径** ('/r/SaaS/comments/...'),
#   而帖侧的同一字段在 provider 里就地拼成了绝对 ('https://www.reddit.com' + permalink,
#   arctic_shift_provider._post_to_dict)。评论侧没拼 -> `comment_store.url` 实测
#   **1,442,910/1,442,910 = 100% 相对**, 于是 lead_pool / delivered_log 里的评论线索
#   也是相对路径 —— 客户复制打不开, 导出里连 comment_id 都没有 (P3 第二半, 见
#   vibe_export_leads)。
#
# 为什么**不**选写入侧 (upsert_comments) 归一 (这是本函数存在的理由, 逐条可查):
#   ① 写入侧只能修**新行** —— 存量 1,442,910 行全是相对, 全表 UPDATE 要重写
#      ~877 MB heap (comment_store 总 1,220 MB; 宿主 79G 盘/7.6G 内存, 当时空闲 ~3.7G)
#      = 大表重写 + WAL 膨胀, 收益却只是把同一条 URL 存成另一种写法;
#   ② 更关键: 修了写入侧**也修不了新候选** —— 评论候选的水位是 per-(product_id, sub_id)
#      (product_match._match_comments), 新订阅/新产品的 since="" 会把**老评论**整批重新
#      匹配一遍, 相对 URL 会源源不断地流进 lead_pool。
#   读取侧 (fts_match_comments -> 唯一的评论->候选漏斗) 归一**一次覆盖全部历史+新增**。
#   归一函数只此一处定义, abs_reddit_url 幂等 (已是绝对的不会重复拼接) ——
#   tests/test_comment_url_absolute.py 用静态守卫钉住"定义只有一处 + 调用只有一处"。
_REDDIT_ABS_PREFIX = "https://www.reddit.com"


def abs_reddit_url(url) -> str:
    """Reddit permalink 归一为**绝对 URL** (幂等; 空值原样返回空串)。

    - '/r/SaaS/comments/x/comment/y/' -> 'https://www.reddit.com/r/SaaS/comments/x/comment/y/'
    - 'https://www.reddit.com/r/...' / 'http://...' / '//...' -> **原样** (不重复拼接)
    - 'reddit.com/r/...' (裸域) -> 'https://www.reddit.com/r/...'
    - 其它协议 (如 'https://redd.it/...') -> 原样
    """
    u = str(url or "").strip()
    if not u:
        return ""
    low = u.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return u
    if u.startswith("//"):          # 协议相对
        return "https:" + u
    if low.startswith("www.reddit.com") or low.startswith("reddit.com"):
        rest = u.split("/", 1)[1] if "/" in u else ""
        return _REDDIT_ABS_PREFIX + ("/" + rest if rest else "")
    if not u.startswith("/"):       # 裸相对路径 'r/SaaS/...'
        u = "/" + u
    return _REDDIT_ABS_PREFIX + u


def _norm_urls(rows: list[dict]) -> list[dict]:
    """评论命中行的 url 就地归一 (fts_match_comments 的**唯一**出口)。

    放在出口而不是各调用方: 这是 comment_store -> 候选/交付 的**唯一漏斗**,
    在这里归一一次, 历史相对行与新增行都被覆盖 (见上面"为什么选读取侧")。
    """
    for _r in rows:
        _r["url"] = abs_reddit_url(_r.get("url"))
    return rows


# ── 评论级线索 (2026-08-21: 词搜采集 → 订阅匹配打分 → lead_pool) ──

def upsert_comments(comments: list[dict], conn=None) -> int:
    """评论入库 (幂等, comment_id 主键; FTS 同步)。返回新增数。

    P2 回填 (2026-09-18, owner 已同意): **被动**补历史行的真实时间 ——
      provider 每轮本来就带回 created_utc, 而存量行里 6.6% (33,270/504,501) 是 0
      (该列 2026-09-13 才加到 upsert 里, 之前的行时间**从未写过**)。
      命中的已存行若库内还是 0 → 写回真实值; **绝不覆盖非 0**
      (WHERE COALESCE(created_utc,0)=0 —— 见 tests/test_comment_ts_fallback.py 逆测)。
      · **零额外上游请求**: 用的就是这一次抓取的回包 (P2 轮转/评论 tick/锚点刷新/
        comment_enrich 全走本函数 → 覆盖面自然最大, 无需在各腿各写一遍);
      · 幂等: 补过之后第二轮回包再命中时 WHERE 不成立 → rowcount=0, 不再写。
    conn: 可注入 (sqlite 纯测试), 与 catalog_fill_comment_dims 同一惯例。
    """
    if not comments:
        return 0
    c = conn if conn is not None else _conn()
    new = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        for cm in comments:
            cid = cm.get("comment_id") or ""
            body = (cm.get("text") or cm.get("body") or "")[:BODY_TRUNCATE]
            if not cid or not body:
                continue
            link_id = cm.get("link_id") or ""
            post_id = link_id[3:] if link_id.startswith("t3_") else link_id
            cur = c.execute(
                "INSERT OR IGNORE INTO comment_store "
                "(comment_id, post_id, sub, author, body, url, score, created_utc, "
                " fetched_at, parent_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (cid, post_id, norm_sub(cm.get("subreddit")),
                 cm.get("author") or "", body, cm.get("permalink") or "",
                 int(cm.get("score") or 0),          # 2026-09-13: 原硬编码 0 (provider 有值)
                 int(cm.get("created_utc") or 0),    # 2026-09-13: 深度口径所需
                 now,
                 (cm.get("parent_id") or "").strip() or None))  # 2026-09-14 §13.5
            if cur.rowcount:
                new += 1
                # 2026-09-03 (评论线索恢复 PG 修复): FTS 双写 SQLite 专用
                # (rowid/虚拟表 — PG 无 → 原无守卫 → PG 下入库即崩 —
                # comment_store 空时从未触发 — 恢复采集后暴露)。PG 用 tsv
                # 生成列 (自动索引 — 无需双写)。
                if not is_pg():
                    c.execute("INSERT OR IGNORE INTO comment_store_fts (rowid, body) "
                              "VALUES (?,?)", (c.execute(
                                  "SELECT rowid FROM comment_store WHERE comment_id=?",
                                  (cid,)).fetchone()[0], body))
            else:
                # 2026-09-14 (§13.5 P1): 老行且 parent_id 空 → 补上 (同一次抓取零成本)。
                # 只补空值 → 不会反复写同一行。
                if (cm.get("parent_id") or "").strip():
                    c.execute("UPDATE comment_store SET parent_id=? WHERE comment_id=? "
                              "AND COALESCE(parent_id,'')=''",
                              ((cm.get("parent_id") or "").strip(), cid))
                # 2026-09-18 (P2 回填, owner 已同意): 老行 **created_utc=0** → 写回
                # 本次回包里的真实时间。**只填 0, 绝不覆盖非 0** (整个 WHERE 就是纪律本身);
                # 回包没带时间 (0/None) → 一条也不写 (宁缺勿错)。
                _cu = int(cm.get("created_utc") or 0)
                if _cu > 0:
                    c.execute("UPDATE comment_store SET created_utc=? WHERE comment_id=? "
                              "AND COALESCE(created_utc,0)=0", (_cu, cid))
        c.commit()
    finally:
        if conn is None:
            c.close()
    return new


def fts_match_comments(query: str, sub: str | None = None,
                       subs: list[str] | None = None,
                       limit: int | None = None,
                       only_new: bool = False,
                       since: str = "") -> list[dict]:
    """FTS 评论匹配 (与 fts_match 同构; SQLite FTS5 词含单引号自动短语包裹;
    PG 用 comment_store.tsv @@ websearch — 2026-09-03 评论线索恢复 PG 分支)。
    2026-08-21 N1: only_new=True → 只查未匹配水位 (matched_at='') 的评论。
    2026-09-15 (按产品水位): since="YYYY-MM-DD HH:MM:SS" → 只查
      fetched_at >= since 的评论。**这是 only_new 的替代** —— 旧的 matched_at 是
      **全局**标记, 谁先搜到谁把评论吃掉, 其他产品再也看不到 (实测损失: 已消费 570 条 +
      正在被抢 1,769 条; 且某产品评论候选恒 0 而它自己的词其实命中 192 条)。
      since 建在 **fetched_at** 上而不是 created_utc —— 实测 created_utc **78% 为空/0**
      (119,479/153,847), 用它做水位会静默跳过绝大多数评论; fetched_at 零空值、
      格式统一 (定长 19 字符)、且随插入单调递增, 是天然的到达序水位。
      两者都给时 **since 优先** (only_new 保留兼容)。
    2026-09-09 (职责边界): limit 默认 None = 全召回 (水位 only_new 已防重;
    评论命中与帖通道一致全交 agent); 传 int 兼容旧调用方 (热度排序保留 —
    仅在显式截断时用作确定性排序, 非相关性语义)。
    subs (2026-09-09 v2.2 Q1 彻底锚点): 清单 sub 集合过滤 (与 sub 互斥,
    subs 优先)。"""
    c = _conn()
    try:
        # PG: tsv 生成列 @@ websearch (与 post_store fts_match PG 分支同构)
        if is_pg():
            _sql = ("SELECT cs.comment_id, cs.post_id, cs.sub, cs.author, "
                    "cs.body, cs.url FROM comment_store cs "
                    "WHERE cs.tsv @@ websearch_to_tsquery('english', %s)")
            _args = [query]
            if since:
                _sql += " AND cs.fetched_at >= %s"
                _args.append(since)
            elif only_new:
                _sql += " AND cs.matched_at = ''"
            if subs:
                marks = ",".join(["%s"] * len(subs))
                _sql += f" AND LOWER(cs.sub) IN ({marks})"
                _args += [norm_sub(s).lower() for s in subs]
            elif sub:
                _sql += " AND cs.sub = %s"
                _args.append(norm_sub(sub))
            if limit is None:
                _sql += " ORDER BY cs.comment_id"   # 确定性 (score 恒 0 无排序意义)
            else:
                _sql += " ORDER BY cs.score DESC LIMIT %s"
                _args.append(int(limit))
            return _norm_urls([dict(r) for r in c.execute(_sql, _args).fetchall()])
        safe_q = '"' + query.replace('"', '""') + '"'
        sql = ("SELECT cs.comment_id, cs.post_id, cs.sub, cs.author, cs.body, cs.url "
               "FROM comment_store_fts f JOIN comment_store cs ON cs.rowid = f.rowid "
               "WHERE comment_store_fts MATCH ?")
        args: list = [safe_q]
        if since:
            sql += " AND cs.fetched_at >= ?"
            args.append(since)
        elif only_new:
            sql += " AND cs.matched_at = ''"
        if subs:
            marks = ",".join(["?"] * len(subs))
            sql += f" AND LOWER(cs.sub) IN ({marks})"
            args += [norm_sub(s).lower() for s in subs]
        elif sub:
            sql += " AND cs.sub = ?"
            args.append(sub)
        if limit is None:
            sql += " ORDER BY cs.comment_id"   # 确定性 (score 恒 0 无排序意义)
        else:
            sql += f" ORDER BY cs.score DESC LIMIT {int(limit)}"
        return _norm_urls(
            [dict(zip(["comment_id", "post_id", "sub", "author", "body", "url"], r))
             for r in c.execute(sql, args).fetchall()])
    finally:
        c.close()
