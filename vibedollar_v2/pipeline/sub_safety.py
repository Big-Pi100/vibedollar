"""L1 sub 安全抽样 + L2 线索精确校验 (触达助手 P1, 2026-09-14)。

文档: docs/outreach-assistant-project-20260913.md
  §3.5 四层模型 / §10 口径(评论移除率为主、抽样为主) / §12 监控 / §13 表结构(已定稿)

本模块负责两件事:
  L1  按 sub 抽样(档案, 零凭据) → 评论移除率(主) + 发帖删帖率(参考) + AutoMod 占比
      + 白拿的 flair 出现率/最活跃时段 → 写 `sub_safety`(PK = lower(sub), 分层 TTL)
  L2  按线索(帖/父评论)批量精确查 100 个/请求 → 写 `lead_pool.thread_*`(TTL 1 天)

三条硬纪律(来自 §10/§12/§13):
  1. **主口径 = 评论移除率** —— 实测 `ClaudeAI` 帖 99% / 评论 3%;
     只看删帖率会把几乎所有 sub 判成"极危险"(竞品只给单一 strict 标签的成因)。
  2. **AutoMod 单独计** —— `removed_by_category='automod_filtered'` 语义是"不确定"
     (常被事后放行), 不能混进"确认移除"。
  3. **抽样率只是参考权重, 不是安全保证** —— 无数据一律返回 unknown, 绝不编造。

不用 provider 的 `fetch_subreddit_posts`: 它会把已删帖**过滤掉**(line 168),
拿去算删帖率会恒等于 0 —— 必须用 raw 端点。
"""

from __future__ import annotations

import time
import urllib.parse

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub

# ── L1 抽样节奏 / TTL (§10.7 定稿) ──────────────────────────────────────────
SUB_SAFETY_EVERY_TICKS = 30        # 每 30 轮抽 1 个 sub (≈41/天 @tick 70s)
SUB_SAFETY_PHASE = 15              # 错相: 15/45/75…(奇) vs 评论锚点 20/40/60…(偶) → 永不撞轮
SUB_SAFETY_PER_STEP = 1            # 每步 1 个 sub (2 个请求: 评论 + 帖子)
SUB_SAFETY_SAMPLE = 100            # 每 sub 样本上限 (= 档案单页上限, 实测 limit 上限 100)
SUB_SAFETY_WINDOW_DAYS = 30        # 取样窗口 (够冷 sub 也凑得出样本)
SUB_SAFETY_TTL_HIGH = 3 * 86400    # 高价值(被订阅引用/近 30 天有交付)
SUB_SAFETY_TTL_MID = 7 * 86400     # 池内其他
SUB_SAFETY_TTL_LOW = 14 * 86400    # 锚点外(按需)
SUB_SAFETY_MIN_N = 30              # 样本 < 30 → low confidence (不参与判定, §10.7)
SUB_SAFETY_DELIVER_WINDOW = 30 * 86400

# ── L2 精确校验 (§10.7) ────────────────────────────────────────────────────
THREAD_CHECK_TTL = 86400           # 已查结果 1 天内复用
THREAD_CHECK_BATCH = 100           # 档案 ids 端点实测 100 个/请求全返回
THREAD_STALE_WEEKLY = 7 * 86400    # 已评分未触达 > 7 天 → 降为每周
DEFAULT_LEAD_CHECK_LIMIT = 200

_SCHEMA_DONE = False
_TICK_SEQ = 0


def _conn():
    return db_conn()


def _one(row):
    """兼容桥取单值 (PG dict-like 行 / sqlite tuple)。对齐 post_store._one。"""
    if row is None:
        return None
    try:
        return row[0]
    except Exception:  # noqa: BLE001
        try:
            return list(row.values())[0]
        except Exception:  # noqa: BLE001
            return None


# ── schema (守卫式 DDL: 先查 catalog, 再限时 ALTER — 见 §13.9) ──────────────

def _pg_table_exists(c, table: str) -> bool:
    try:
        row = c.execute("SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema='public' AND table_name=?", (table,)).fetchone()
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def _pg_column_exists(c, table: str, column: str) -> bool:
    try:
        row = c.execute("SELECT 1 FROM information_schema.columns "
                        "WHERE table_name=? AND column_name=?", (table, column)).fetchone()
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def _pg_try_ddl(c, sql: str, label: str) -> bool:
    """执行一条 PG DDL — 锁等待上限 3s, 失败只告警不抛 (启动路径永不卡死)。

    禁止裸写 `ADD COLUMN IF NOT EXISTS` 而不先查 catalog: 它会**先拿锁再判存在性**
    —— 正是 4.5h 停产事故的成因 (docs/post-store-lock-incident-and-ddl-guard-20260913.md)。
    """
    try:
        c.commit()
        c.execute("SET lock_timeout = '3s'")
        c.execute(sql)
        c.execute("RESET lock_timeout")
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[sub_safety.init] DDL 跳过 ({label}): {e!r}", flush=True)
        return False


# §13 定稿的表结构。全部 nullable / 无 default → PG 只改元数据、不重写表。
_NEW_TABLES = [
    ("sub_safety", """
        CREATE TABLE IF NOT EXISTS sub_safety (
            sub              TEXT PRIMARY KEY,
            c_removal_rate   REAL,
            c_removed_n      INTEGER,
            c_sample_n       INTEGER,
            p_removal_rate   REAL,
            p_removed_n      INTEGER,
            p_sample_n       INTEGER,
            automod_rate     REAL,
            automod_n        INTEGER,
            flair_rate       REAL,
            top_hours        SMALLINT[],
            rules_text       TEXT,
            rules_url        TEXT,
            rules_fetched_at TIMESTAMPTZ,
            sr_restrict_commenting BOOLEAN,
            sr_restrict_posting    BOOLEAN,
            sr_link_flair_enabled  BOOLEAN,
            sr_submit_text         TEXT,
            source           TEXT,
            fetched_at       TIMESTAMPTZ
        )"""),
    ("user_sub_ban", """
        CREATE TABLE IF NOT EXISTS user_sub_ban (
            api_key    TEXT NOT NULL,
            sub        TEXT NOT NULL,
            note       TEXT,
            created_at TIMESTAMPTZ,
            PRIMARY KEY (api_key, sub)
        )"""),
    # 2026-09-23 (owner: "养号能否做成触达界面"): 养号台账 —— 与交付/线索**完全分开**的独立日志。
    #   为什么单独记: 养号不是触达, 没有 lead/交付行可挂; 但要能回答"今天养了几条/karma 涨了没"。
    # 2026-09-23 (owner: "养号也应该让 agent 完成, 直接复制草稿, 而不是复制任务书"):
    #   养号草稿也要**服务端存一份**, 和触达一样 —— agent 写, 用户在 app 里一键复制。
    ("warmup_draft", """
        CREATE TABLE IF NOT EXISTS warmup_draft (
            api_key    TEXT NOT NULL,
            sub        TEXT NOT NULL,
            post_id    TEXT NOT NULL,
            draft      TEXT,
            created_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ,
            PRIMARY KEY (api_key, sub, post_id)
        )"""),
    ("warmup_log", """
        CREATE TABLE IF NOT EXISTS warmup_log (
            id          SERIAL PRIMARY KEY,
            api_key     TEXT NOT NULL,
            username    TEXT,
            sub         TEXT NOT NULL,
            post_id     TEXT,
            comment_id  TEXT,
            draft       TEXT,
            state       TEXT,
            declared_at TIMESTAMPTZ,
            checked_at  TIMESTAMPTZ
        )"""),
]

_NEW_COLUMNS = [
    # L4 账号自填 (§13.4)
    ("api_keys", "reddit_username", "TEXT"),
    ("api_keys", "reddit_karma", "INTEGER"),
    ("api_keys", "reddit_account_age_days", "INTEGER"),
    # 触达监控 (§12/§13.4) — P2b 用, 先建好避免二次迁移
    ("delivered_log", "outreach_comment_id", "TEXT"),
    ("delivered_log", "outreach_author", "TEXT"),
    # 2026-09-24 (§3.39): 归属来源 —— 'author' 档案如实返回 / 'query' 档案没给作者(不代表谁删的),
    #   存的是**我们查询的用户名**（熔断/节流按 outreach_author 计数, 存 [deleted] 会漏判）。
    ("delivered_log", "outreach_author_src", "TEXT"),
    ("delivered_log", "outreach_state", "TEXT"),
    ("delivered_log", "outreach_removal_reason", "TEXT"),
    ("delivered_log", "outreach_posted_at", "TIMESTAMPTZ"),
    ("delivered_log", "outreach_checked_at", "TIMESTAMPTZ"),
    # 2026-09-23 (owner: 复制草稿 = 用户声明已发): 声明与证据**分列** —— 声明只让线索
    #   离开"待处理"; "已发出"仍以 outreach_comment_id 为准 (§3.14)。
    ("delivered_log", "outreach_declared_at", "TIMESTAMPTZ"),
    # 2026-09-23 (发现游标, 修 bug): 原先 _last_check 取 MAX(delivered_log.outreach_checked_at),
    #   而"立即核对/声明"也会写 checked_at → **用户点一下核对就把发现窗口往前推**,
    #   可能跳过更早发的评论 (静默丢触达)。游标只能由**发现腿**推进 → 独立列。
    ("api_keys", "outreach_discover_at", "TIMESTAMPTZ"),
    # 2026-09-23 (owner: "贴链接查不到会不会一直盯?"): 贴进来的 comment_id **必须记住并重试** ——
    #   否则用户以为在盯、其实那条 id 早被丢了 (查不到就什么都不做 = 静默失效 §1.1)。
    ("delivered_log", "outreach_claim_comment_id", "TEXT"),
    ("delivered_log", "outreach_claim_at", "TIMESTAMPTZ"),
    ("delivered_log", "outreach_claim_tries", "INTEGER"),
    ("delivered_log", "outreach_claim_checked_at", "TIMESTAMPTZ"),
    ("delivered_log", "outreach_score", "INTEGER"),
    ("delivered_log", "outreach_replies_n", "INTEGER"),
    # L2 现查缓存 (§13.4)
    ("lead_pool", "thread_removed", "BOOLEAN"),
    ("lead_pool", "thread_locked", "BOOLEAN"),
    ("lead_pool", "thread_archived", "BOOLEAN"),
    ("lead_pool", "thread_over18", "BOOLEAN"),
    ("lead_pool", "thread_stickied", "BOOLEAN"),
    ("lead_pool", "thread_distinguished", "BOOLEAN"),
    ("lead_pool", "thread_dup_hit", "TEXT"),
    ("lead_pool", "thread_checked_at", "TIMESTAMPTZ"),
    # sub 社区政策 (2026-09-14 残留补齐): 零凭据可得, 比散文规则更硬 ——
    # 实测 Reddit 的 rules/about/wiki 端点对本机 IP **全 403**, 但 Arctic 的
    # subreddits/search 返回 restrict_commenting/restrict_posting/
    # link_flair_enabled/submit_text —— 这些才是"能不能说上话"的直接门槛。
    ("sub_safety", "sr_restrict_commenting", "BOOLEAN"),
    ("sub_safety", "sr_restrict_posting", "BOOLEAN"),
    ("sub_safety", "sr_link_flair_enabled", "BOOLEAN"),
    ("sub_safety", "sr_submit_text", "TEXT"),
    ("sub_safety", "rules_source", "TEXT"),      # 出处: submit_text|public_description|''
    # agent 写的那版草稿 (2026-09-14 owner: "草稿由 agent 写" → 存回来给 app 显示)
    ("delivered_log", "outreach_draft", "TEXT"),
    # 2026-09-23 (owner: "养号的帖子发出去会监控效果吗? 和触达那样"): 养号评论也要复查
    #   **效果** —— 存活状态、赞数(≈karma)、有没人回。没有这三列就只能"记一笔然后忘掉"。
    ("warmup_log", "score", "INTEGER"),
    ("warmup_log", "replies_n", "INTEGER"),
    ("warmup_log", "checks_n", "INTEGER"),
]


def ensure_schema(conn=None) -> bool:
    """幂等建表/加列 (每进程一次)。返回 True = 全部就绪。

    post_store.flair / comment_store.parent_id 不在此处 —— 属 post_store 模块
    的 `_pg_ensure_schema` (与它们的表同域)。
    """
    global _SCHEMA_DONE
    if _SCHEMA_DONE:
        return True
    c = conn or _conn()
    ok = True
    try:
        for name, ddl in _NEW_TABLES:
            if not _pg_table_exists(c, name):
                ok &= _pg_try_ddl(c, ddl, name)
        for table, col, typ in _NEW_COLUMNS:
            if not _pg_column_exists(c, table, col):
                ok &= _pg_try_ddl(
                    c, f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ}",
                    f"{table}.{col}")
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety.init] schema 检查异常: {e!r}", flush=True)
        ok = False
    if ok:
        _SCHEMA_DONE = True
    return ok


# ── L1 抽样: 纯函数分类 (可单测) ───────────────────────────────────────────

def classify_comments(rows: list[dict]) -> dict:
    """评论样本 → {n, removed, deleted, hours}。

    `removed` = 被移除 (body='[removed]' 或 removal_reason 非空) —— **主口径**;
    `deleted` = 作者自删 (body='[deleted]') —— 与 sub 严格度**无关**, 只作参考;
    评论对象无 `removed_by_category`(实测) → AutoMod 无法在评论侧识别, 故不计 automod。
    """
    n = len(rows)
    removed = deleted = 0
    hours: dict[int, int] = {}
    for r in rows:
        body = (r.get("body") or "").strip()
        reason = (r.get("removal_reason") or r.get("mod_reason_title") or "").strip()
        if body == "[deleted]":
            deleted += 1
        elif body == "[removed]" or reason:
            removed += 1
        cu = int(r.get("created_utc") or 0)
        if cu > 0:
            try:
                h = time.gmtime(cu).tm_hour
            except Exception:  # noqa: BLE001
                continue
            hours[h] = hours.get(h, 0) + 1
    return {"n": n, "removed": removed, "deleted": deleted, "hours": hours}


def classify_posts(rows: list[dict]) -> dict:
    """帖子样本 → {n, removed, automod, deleted, flair_n}。

    removed  = removed_by_category / removed_by / selftext='[removed]' / 标题 [ Removed
    automod  = removed_by_category == 'automod_filtered' (**不确定**, 单独计)
    flair_n  = link_flair_text 非空 (白拿: 判断该 sub 是否强制 flair)
    """
    n = len(rows)
    removed = automod = deleted = flair_n = 0
    for r in rows:
        rbc = (r.get("removed_by_category") or "").strip()
        rby = (r.get("removed_by") or "").strip()
        st = (r.get("selftext") or "").strip()
        ti = (r.get("title") or "").strip()
        if st == "[deleted]" or ti == "[deleted]":
            deleted += 1
        if rbc or rby or st == "[removed]" or ti == "[removed]" or ti.startswith("[ Removed"):
            removed += 1
        if rbc == "automod_filtered":
            automod += 1
        if (r.get("link_flair_text") or "").strip():
            flair_n += 1
    return {"n": n, "removed": removed, "automod": automod,
            "deleted": deleted, "flair_n": flair_n}


def top_hours(hours: dict[int, int], k: int = 3) -> list[int]:
    """时段直方图 → 最活跃的 k 个整点 (UTC, 按条数降序)。"""
    if not hours:
        return []
    return [h for h, _ in sorted(hours.items(), key=lambda kv: (-kv[1], kv[0]))[:k]]


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _sample(kind: str, sub: str, limit: int = SUB_SAFETY_SAMPLE) -> list[dict]:
    """raw 取一页 (sort=desc, 窗口 SUB_SAFETY_WINDOW_DAYS) — 1 个请求。

    **快速失败** (retries=1, timeout=15): 本函数跑在调度 tick 内 —— 单请求最坏
    15s, 两个请求 30s, 不会把 60s 的 tick 心跳拉长到分钟级 (tick 周期决定整条
    调度的心跳, 见 §10.7 教训)。失败就让该 sub 留在到期队列, 下一轮再抽。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    after = int(time.time()) - SUB_SAFETY_WINDOW_DAYS * 86400
    q = urllib.parse.quote(sub)
    url = (f"{_asp.ENDPOINT}/{kind}/search?subreddit={q}"
           f"&limit={min(limit, 100)}&after={after}&sort=desc")
    data = _asp._get(url, timeout=15, retries=1, wait_sec=3)
    if not data:
        return []
    return list(data.get("data") or [])


def sample_sub(sub: str, with_posts: bool = True) -> dict | None:
    """抽一个 sub 的 L1 数据 (2 个请求: 评论 + 帖子)。

    撞 429 → 返回 None (下轮再来), 不写半截数据。
    返回 dict 可直接喂 `upsert_safety`。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    s = norm_sub(sub)
    if not s:
        return None
    rl0 = float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0)
    crows = _sample("comments", s)
    if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl0:
        return None                      # 429 → 让路, 不写半截
    if not crows:
        return None                      # 空样本 (冷 sub / 请求失败) → 不写, 留 unknown
    cc = classify_comments(crows)
    pc = {"n": 0, "removed": 0, "automod": 0, "deleted": 0, "flair_n": 0}
    if with_posts:
        prows = _sample("posts", s)
        if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) <= rl0:
            pc = classify_posts(prows)
    return {
        "sub": s.lower(),
        "c_removed_n": cc["removed"], "c_sample_n": cc["n"],
        "c_removal_rate": _rate(cc["removed"], cc["n"]),
        "p_removed_n": pc["removed"], "p_sample_n": pc["n"],
        "p_removal_rate": _rate(pc["removed"], pc["n"]),
        "automod_n": pc["automod"], "automod_rate": _rate(pc["automod"], pc["n"]),
        "flair_rate": _rate(pc["flair_n"], pc["n"]),
        "top_hours": top_hours(cc["hours"]),
        "source": "arctic-shift comments/search+posts/search",
    }


def upsert_safety(sub: str, st: dict) -> bool:
    """写 sub_safety (PK = lower(sub))。"""
    ensure_schema()
    s = norm_sub(sub).lower()
    hours = "{" + ",".join(str(int(h)) for h in (st.get("top_hours") or [])) + "}"
    c = _conn()
    try:
        c.execute(
            "INSERT INTO sub_safety (sub, c_removal_rate, c_removed_n, c_sample_n, "
            " p_removal_rate, p_removed_n, p_sample_n, automod_rate, automod_n, "
            " flair_rate, top_hours, source, fetched_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?::smallint[],?, now()) "
            "ON CONFLICT (sub) DO UPDATE SET "
            " c_removal_rate=EXCLUDED.c_removal_rate, c_removed_n=EXCLUDED.c_removed_n, "
            " c_sample_n=EXCLUDED.c_sample_n, p_removal_rate=EXCLUDED.p_removal_rate, "
            " p_removed_n=EXCLUDED.p_removed_n, p_sample_n=EXCLUDED.p_sample_n, "
            " automod_rate=EXCLUDED.automod_rate, automod_n=EXCLUDED.automod_n, "
            " flair_rate=EXCLUDED.flair_rate, top_hours=EXCLUDED.top_hours, "
            " source=EXCLUDED.source, fetched_at=now()",
            (s, st.get("c_removal_rate"), st.get("c_removed_n"), st.get("c_sample_n"),
             st.get("p_removal_rate"), st.get("p_removed_n"), st.get("p_sample_n"),
             st.get("automod_rate"), st.get("automod_n"),
             st.get("flair_rate"), hours, st.get("source") or "arctic-shift"))
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[sub_safety] upsert 失败 {s}: {e!r}", flush=True)
        return False
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


# ── 社区政策元数据 (规则/门槛, 变化极慢 → 长 TTL) ─────────────────────────
SUB_META_TTL = 30 * 86400          # 30 天 (规则/门槛几乎不变)


def sample_sub_meta(sub: str) -> dict | None:
    """取 sub 的社区政策元数据 (1 个请求)。

    来源 `/api/subreddits/search`。**诚实说明**: 实测(2026-09-14)Reddit 的
    `/about/rules.json`、`/about.json`、`/wiki/config/automoderator.json` 对本机
    IP **全部 403** → **拿不到官方 rules 数组**。退而取版主自写的 `submit_text`
    (发帖页须知, 常直接列规则) + `public_description`, 并给出人类可点的规则页 URL。
    同时拿到三条**直接决定"能不能说上话"**的布尔门槛 —— 这比散文规则更好用。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    s = norm_sub(sub)
    if not s:
        return None
    q = urllib.parse.quote(s)
    url = f"{_asp.ENDPOINT}/subreddits/search?subreddit={q}&limit=1"
    data = _asp._get(url, timeout=15, retries=1, wait_sec=3)
    rows = list((data or {}).get("data") or [])
    if not rows:
        return None
    r = rows[0]
    name = str(r.get("display_name") or "").strip()
    if name.lower() != s.lower():
        return None                      # 前缀搜索可能返回别的 sub → 宁缺勿猜
    submit = (r.get("submit_text") or "").strip()
    desc = (r.get("public_description") or "").strip()
    # 标明出处, 便于人判断可信度: submit_text = 版主自写的发帖须知(首选);
    # 没有则退回公开简介并用前缀标注 (宁缺勿猜 —— 不把简介冒充规则)
    rules_text = submit[:4000] if submit else (f"[public_description] {desc}"[:4000] if desc else "")
    return {
        "rules_text": rules_text or None,
        "rules_url": f"https://www.reddit.com/r/{name}/about/rules/" if name else None,
        # 出处**显式成字段** (2026-09-14): 原来只靠文本前缀标注, 存量里因此出现
        # 19 条"简介冒充规则且无标记" (r/SaaS: submit_text 为空, 存的却是简介原文,
        # 与 sub_catalog.public_description 逐字相同) —— 消费方无法分辨。
        "rules_source": ("submit_text" if submit
                         else ("public_description" if desc else "")),
        "sr_restrict_commenting": bool(r.get("restrict_commenting")),
        "sr_restrict_posting": bool(r.get("restrict_posting")),
        "sr_link_flair_enabled": bool(r.get("link_flair_enabled")),
        "sr_submit_text": submit[:2000] or None,
    }


def upsert_meta(sub: str, meta: dict) -> bool:
    """写社区政策 (INSERT ... ON CONFLICT) —— **只碰元数据列, 不动两率/样本量**。"""
    ensure_schema()
    s = norm_sub(sub).lower()
    c = _conn()
    try:
        c.execute(
            "INSERT INTO sub_safety (sub, rules_text, rules_url, rules_fetched_at, "
            " sr_restrict_commenting, sr_restrict_posting, sr_link_flair_enabled, "
            " sr_submit_text, rules_source) VALUES (?,?,?, now(), ?,?,?,?,?) "
            "ON CONFLICT (sub) DO UPDATE SET rules_text=EXCLUDED.rules_text, "
            " rules_url=EXCLUDED.rules_url, rules_fetched_at=now(), "
            " sr_restrict_commenting=EXCLUDED.sr_restrict_commenting, "
            " sr_restrict_posting=EXCLUDED.sr_restrict_posting, "
            " sr_link_flair_enabled=EXCLUDED.sr_link_flair_enabled, "
            " sr_submit_text=EXCLUDED.sr_submit_text, "
            " rules_source=EXCLUDED.rules_source",
            (s, meta.get("rules_text"), meta.get("rules_url"),
             meta.get("sr_restrict_commenting"), meta.get("sr_restrict_posting"),
             meta.get("sr_link_flair_enabled"), meta.get("sr_submit_text"),
             meta.get("rules_source")))
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[sub_safety] upsert_meta 失败 {s}: {e!r}", flush=True)
        return False
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def meta_due(fetched) -> bool:
    """政策元数据是否需要(重)取: 从没取过 / 超过 SUB_META_TTL。"""
    if fetched is None:
        return True
    try:
        ts = (fetched.timestamp() if hasattr(fetched, "timestamp")
              else time.mktime(time.strptime(str(fetched)[:19], "%Y-%m-%d %H:%M:%S")))
        return (time.time() - ts) >= SUB_META_TTL
    except Exception:  # noqa: BLE001
        return True


# ── 分层 TTL / 到期挑选 ────────────────────────────────────────────────────

def tier_sql_params() -> tuple[str, tuple]:
    """高价值判定 SQL 片段 (被 active 订阅清单引用 或 近 30 天有交付)。

    时间戳**内联**为字面量 (本地 time.strftime 生成, 无注入面) —— 避免在
    `x.sub` 被替换成占位符时算错参数顺序 (踩过一次)。
    """
    since = time.strftime("%Y-%m-%d %H:%M:%S",
                          time.localtime(time.time() - SUB_SAFETY_DELIVER_WINDOW))
    frag = ("CASE WHEN EXISTS (SELECT 1 FROM product_sub_list p "
            "                 WHERE lower(p.sub) = lower(x.sub)) THEN 2 "
            "          WHEN EXISTS (SELECT 1 FROM delivered_log d "
            "                 WHERE lower(d.subreddit) = lower(x.sub) "
            f"                   AND d.ts >= '{since}') THEN 2 "
            "          ELSE 1 END")
    return frag, ()


def tier_for(sub: str) -> int:
    """单个 sub 的价值分层 (2=高价值 / 1=池内 / 0=锚点外)。"""
    s = norm_sub(sub)
    if not s:
        return 0
    frag, _ = tier_sql_params()
    c = _conn()
    try:
        r = c.execute("SELECT " + frag + " AS v FROM (SELECT ? AS sub) x", (s,)).fetchone()
        return int(_one(r) or 1)
    except Exception:  # noqa: BLE001
        return 1
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def ttl_for_tier(tier: int) -> int:
    return SUB_SAFETY_TTL_HIGH if tier >= 2 else SUB_SAFETY_TTL_MID


def _anchor_subs(limit: int = 200) -> list[str]:
    """active 锚点清单 (价值分层降序, 再按名) —— 供 `--force` 预填用 (忽略 TTL)。"""
    frag, _ = tier_sql_params()
    c = _conn()
    try:
        rows = c.execute("SELECT x.sub, " + frag + " AS v FROM sub_monitor x "
                         "WHERE x.status='active'").fetchall()
        pairs = []
        for r in rows:
            try:
                pairs.append((str(_one(r) or ""), int(r[1] or 1)))
            except Exception:  # noqa: BLE001
                pairs.append((str(_one(r) or ""), 1))
        pairs = [p for p in pairs if p[0]]
        pairs.sort(key=lambda p: (-p[1], p[0].lower()))
        return [p[0] for p in pairs[:limit]]
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] _anchor_subs 失败: {e!r}", flush=True)
        return []
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def due_subs(limit: int = SUB_SAFETY_PER_STEP) -> list[dict]:
    """挑出到期待抽的 sub: 锚点(sub_monitor active)按分层 TTL + 按需 sub(LOW)。

    返回 [{"sub":..., "tier":..., "ttl":..., "fetched_at":...}], 最久未抽优先。
    """
    ensure_schema()
    frag, _ = tier_sql_params()
    c = _conn()
    out: list[dict] = []
    try:
        rows = c.execute(
            "SELECT x.sub, s.fetched_at, s.rules_fetched_at, " + frag + " AS v FROM sub_monitor x "
            "LEFT JOIN sub_safety s ON s.sub = lower(x.sub) "
            "WHERE x.status='active'").fetchall()
        cand = []
        now = time.time()
        for r in rows:
            sub = str(_one(r) or "")
            try:
                fet = r[1]
                meta_fet = r[2]
                tier = int(r[3] or 1)
            except Exception:  # noqa: BLE001
                fet, meta_fet, tier = None, None, 1
            age = None
            if fet is not None:
                try:
                    age = now - (fet.timestamp() if hasattr(fet, "timestamp")
                                 else time.mktime(time.strptime(str(fet)[:19], "%Y-%m-%d %H:%M:%S")))
                except Exception:  # noqa: BLE001
                    age = None
            ttl = ttl_for_tier(tier)
            rates_due = (age is None or age >= ttl)
            m_due = meta_due(meta_fet)
            if rates_due or m_due:
                cand.append({"sub": sub, "tier": tier, "ttl": ttl,
                             "fetched_at": str(fet) if fet else None,
                             "age": age if age is not None else 10 ** 9,
                             "rates_due": rates_due, "meta_due": m_due})
        # 高价值优先, 再按最久未抽 (预填时 tier2 的 161 个订阅 sub 先覆盖,
        # 而不是按字母序从 "3Dprinting" 开始)
        cand.sort(key=lambda d: (-d["tier"], -(d["age"] or 0), d["sub"]))
        out = cand[:limit]
        # 按需 sub (锚点外): 有线索/交付但从未抽过 → LOW
        if len(out) < limit:
            have = {d["sub"].lower() for d in out}
            rows2 = c.execute(
                "SELECT DISTINCT x.sub FROM ("
                "  SELECT subreddit AS sub FROM lead_pool WHERE subreddit <> '' "
                "  UNION SELECT subreddit AS sub FROM delivered_log WHERE subreddit <> ''"
                ") x LEFT JOIN sub_safety s ON s.sub = lower(x.sub) "
                "WHERE s.sub IS NULL ORDER BY 1 LIMIT ?", (limit * 4,)).fetchall()
            for r in rows2:
                sub = str(_one(r) or "")
                if not sub or sub.lower() in have:
                    continue
                out.append({"sub": sub, "tier": 0, "ttl": SUB_SAFETY_TTL_LOW,
                            "fetched_at": None, "age": None, "on_demand": True,
                            "rates_due": True, "meta_due": True})
                if len(out) >= limit:
                    break
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] due_subs 失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def safety_due(tick_seq: int) -> bool:
    """该 tick 是否轮到抽 L1 (纯函数, 便于单测)。

    错相: 评论锚点用 `tick % 20 == 0`(偶数), 本函数用 `tick % 30 == 15`(奇数)
    → **同一轮绝不做两件外部请求** (§10.7 的硬要求)。
    """
    if SUB_SAFETY_EVERY_TICKS <= 0:
        return False
    return tick_seq % SUB_SAFETY_EVERY_TICKS == SUB_SAFETY_PHASE


def step(rl_hit: int = 0) -> dict:
    """tick 内接续步 — 与 post 拉取/评论刷新**同线程、不同轮** (见 safety_due)。"""
    global _TICK_SEQ
    _TICK_SEQ += 1
    if rl_hit:
        return {"skipped": "rate_limited", "tick": _TICK_SEQ}
    if not safety_due(_TICK_SEQ):
        return {"skipped": "not_due", "tick": _TICK_SEQ}
    try:
        cand = due_subs(SUB_SAFETY_PER_STEP)
        done, metas = [], []
        for d in cand:
            if d.get("rates_due", True):
                st = sample_sub(d["sub"])
                if st and upsert_safety(d["sub"], st):
                    done.append({"sub": st["sub"], "c_removal_rate": st["c_removal_rate"],
                                 "c_n": st["c_sample_n"], "p_removal_rate": st["p_removal_rate"],
                                 "p_n": st["p_sample_n"]})
            if d.get("meta_due", True):
                m = sample_sub_meta(d["sub"])
                if m and upsert_meta(d["sub"], m):
                    metas.append(d["sub"])
        return {"tick": _TICK_SEQ, "sampled": done, "meta": metas, "due": len(cand)}
    except Exception as e:  # noqa: BLE001 — 抽样失败绝不影响主链
        return {"tick": _TICK_SEQ, "err": str(e)[:120]}


# ── 读侧 (MCP 工具用) ──────────────────────────────────────────────────────

_CONF_OK = "ok"
_CONF_LOW = "low"


def confidence_of(n_sample) -> str:
    try:
        n = int(n_sample or 0)
    except Exception:  # noqa: BLE001
        n = 0
    return _CONF_OK if n >= SUB_SAFETY_MIN_N else _CONF_LOW


def strictness_of(c_rate) -> str:
    """评论移除率 → 参考标签 (阈值写在代码里, 便于一处调)。"""
    if c_rate is None:
        return "unknown"
    try:
        r = float(c_rate)
    except Exception:  # noqa: BLE001
        return "unknown"
    if r < 0.01:
        return "safe"
    if r <= 0.05:
        return "moderate"
    return "strict"


def get_safety(sub: str) -> dict | None:
    """读 sub_safety 原始行 (无 → None)。"""
    ensure_schema()
    s = norm_sub(sub).lower()
    if not s:
        return None
    c = _conn()
    try:
        r = c.execute(
            "SELECT sub, c_removal_rate, c_removed_n, c_sample_n, p_removal_rate, "
            "p_removed_n, p_sample_n, automod_rate, automod_n, flair_rate, top_hours, "
            "rules_text, rules_url, rules_fetched_at, sr_restrict_commenting, "
            "sr_restrict_posting, sr_link_flair_enabled, sr_submit_text, source, fetched_at "
            "FROM sub_safety WHERE sub=?", (s,)).fetchone()
        if not r:
            return None
        keys = ["sub", "c_removal_rate", "c_removed_n", "c_sample_n", "p_removal_rate",
                "p_removed_n", "p_sample_n", "automod_rate", "automod_n", "flair_rate",
                "top_hours", "rules_text", "rules_url", "rules_fetched_at",
                "sr_restrict_commenting", "sr_restrict_posting", "sr_link_flair_enabled",
                "sr_submit_text", "source", "fetched_at"]
        out = {}
        for i, k in enumerate(keys):
            try:
                v = r[i]
            except Exception:  # noqa: BLE001
                v = None
            out[k] = v
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] get 失败 {s}: {e!r}", flush=True)
        return None
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _gates(row: dict) -> list[str]:
    """一眼可读的硬门槛 (客户最先要知道的) —— 来自社区政策元数据。

    ⚠️ **只用有区分度的字段**。实测(2026-09-14)`restrict_posting` 在 Reddit 上
    近乎**恒为 true**(抽样 80/80, 连 r/AskReddit 都是 true —— 该字段含"先过 mod
    审核队列"之意) → 把它当门槛会让**每个 sub 都报"限制发帖"**, 是噪音不是信息。
    有区分度的是:
      - `restrict_commenting`(回帖场景的核心门槛; 实测 2/80)
      - `link_flair_enabled`(发帖必须选 flair; 实测 55/80)
    `restrict_posting` 仍照存(原始事实, 视图里可查), 但**不进 gates**。
    """
    g = []
    if row.get("sr_restrict_commenting"):
        g.append("限制评论: 需已被该社区批准才能发言")
    if row.get("sr_link_flair_enabled"):
        g.append("发帖需选 flair")
    return g


def safety_view(sub: str) -> dict:
    """MCP `vibe_sub_safety(sub)` 的返回体。

    无数据 → `known=False` + `queued=True` (下个抽样轮次取), **绝不编造**。
    """
    s = norm_sub(sub)
    if not s:
        return {"sub": "", "known": False, "error": "empty sub"}
    row = get_safety(s)
    if not row or row.get("fetched_at") is None:
        return {
            "sub": s, "known": False, "queued": True,
            "hint": ("尚无该 sub 的安全抽样数据 — 已排入抽样队列(每 30 轮抽 1 个, "
                     "锚点优先); 请稍后再查, 或用 agent 的 sub 清单页面查看已就绪的 sub"),
        }
    # 新鲜度
    stale = False
    fet = row.get("fetched_at")
    if fet is not None:
        try:
            age = time.time() - (fet.timestamp() if hasattr(fet, "timestamp")
                                 else time.mktime(time.strptime(str(fet)[:19],
                                                                "%Y-%m-%d %H:%M:%S")))
            stale = age >= ttl_for_tier(tier_for(s))
        except Exception:  # noqa: BLE001
            stale = False
    return {
        "sub": s,
        "known": True,
        "as_of": str(fet) if fet else None,
        "stale": stale,
        # ── 主口径: 评论移除率 (§10.1) ──
        "comment_removal_rate": row.get("c_removal_rate"),
        "comment_sample_n": row.get("c_sample_n"),
        "comment_removed_n": row.get("c_removed_n"),
        # ── 参考口径: 发帖删帖率 (§10.6 细则①) ──
        "post_removal_rate": row.get("p_removal_rate"),
        "post_sample_n": row.get("p_sample_n"),
        "post_removed_n": row.get("p_removed_n"),
        # ── AutoMod: 不确定, 单独计 (§3/§10.5) ──
        "automod_rate": row.get("automod_rate"),
        "automod_n": row.get("automod_n"),
        # ── 白拿 (§10.6 细则③) ──
        "flair_rate": row.get("flair_rate"),
        "top_hours_utc": row.get("top_hours"),
        # ── 社区政策 / 门槛 (2026-09-14 补齐; 官方 rules 端点 403 拿不到, 见 sample_sub_meta) ──
        "gates": _gates(row),
        "restrict_commenting": row.get("sr_restrict_commenting"),
        "restrict_posting": row.get("sr_restrict_posting"),
        "link_flair_enabled": row.get("sr_link_flair_enabled"),
        "rules_text": row.get("rules_text"),
        "rules_url": row.get("rules_url"),
        "rules_fetched_at": (str(row.get("rules_fetched_at"))
                             if row.get("rules_fetched_at") else None),
        "source": row.get("source"),
        "confidence": confidence_of(row.get("c_sample_n")),
        "strictness_label": strictness_of(row.get("c_removal_rate")),
        "note": ("**评论移除率 = 回帖主参考**; 发帖删帖率仅供参考"
                 "(实测同一 sub 帖 99% / 评论 3%)。抽样率是参考权重, **不是安全保证**; "
                 "真正判据是内容自检(L3) + 账号(L4) + 该 sub 规则。"),
    }


# ── L2 精确校验 (§10.7: 100 个/请求, TTL 1 天) ─────────────────────────────

def _strip_kind(x) -> str:
    """去掉 Reddit 全名前缀 (t3_/t1_/t4_/t6_)。

    ⚠️ 不可用 `x.lstrip("t13_")` —— 那是**字符集**语义, 会把以 1/3/t 开头的
    base36 id 剥坏 (仓库记录过同类 bug: subname.norm_sub 的 lstrip("r/"))。
    """
    s = str(x or "").strip()
    low = s.lower()
    for p in ("t3_", "t1_", "t4_", "t6_"):
        if low.startswith(p):
            return s[3:]
    return s


def _fetch_ids(kind: str, ids: list[str]) -> dict:
    """批量精确查 `/api/{kind}/ids?ids=` (实测 100 个/请求全返回)。"""
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    out: dict[str, dict] = {}
    clean = [_strip_kind(i) for i in (ids or []) if str(i).strip()]
    for i in range(0, len(clean), THREAD_CHECK_BATCH):
        chunk = [x for x in clean[i:i + THREAD_CHECK_BATCH] if x]
        if not chunk:
            continue
        url = f"{_asp.ENDPOINT}/{kind}/ids?ids={','.join(chunk)}"
        data = _asp._get(url, timeout=20, retries=2, wait_sec=5)
        if not data:
            if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0):
                break
            continue
        for r in (data.get("data") or []):
            rid = str(r.get("id") or "").strip()
            if not rid:
                continue
            body = (r.get("body") or r.get("selftext") or "").strip()
            removed = bool((r.get("removed_by_category") or "").strip())
            removed = removed or bool((r.get("removed_by") or "").strip())
            removed = removed or bool((r.get("removal_reason") or "").strip())
            removed = removed or body in ("[removed]",)
            out[rid] = {
                "removed": removed,
                "locked": bool(r.get("locked")),
                "archived": bool(r.get("archived")),
                "over18": bool(r.get("over_18")),
                "stickied": bool(r.get("stickied")),
                "distinguished": bool(r.get("distinguished")),
            }
    return out


def due_leads(limit: int = DEFAULT_LEAD_CHECK_LIMIT, scored_only: bool = False,
              include_stale_weekly: bool = True) -> list[dict]:
    """挑出需要 L2 现查的线索 (TTL 1 天; 已评分未触达 > 7 天降为每周)。"""
    ensure_schema()
    c = _conn()
    try:
        sql = ("SELECT id, url, comment_id FROM lead_pool "
               "WHERE url <> '' AND (thread_checked_at IS NULL "
               "      OR thread_checked_at < now() - interval '1 day')")
        if scored_only:
            sql += (" AND EXISTS (SELECT 1 FROM scoring_feedback f "
                    "WHERE f.url = lead_pool.url AND f.user_verdict = 'relevant'")
            sql += ("" if include_stale_weekly else
                    " AND (lead_pool.thread_checked_at IS NULL "
                    "OR lead_pool.thread_checked_at < now() - interval '7 days')")
            sql += ")"
            # "未触达" = 监控(P2b)还没记到任何触达动作 → 只有这些才值得每天保鲜。
            # ⚠️ outreach_* 在 **delivered_log** 上(§13.4), 不在 lead_pool → 按 url 关联。
            # (2026-09-14 线上实测抓到: 写成 lead_pool.outreach_comment_id → UndefinedColumn)
            sql += (" AND NOT EXISTS (SELECT 1 FROM delivered_log d "
                    "WHERE d.url = lead_pool.url AND (d.outreach_comment_id IS NOT NULL "
                    "OR d.outreach_state IS NOT NULL))")
        sql += " ORDER BY id DESC LIMIT ?"
        rows = c.execute(sql, (limit,)).fetchall()
        out = []
        for r in rows:
            out.append({"id": _one(r),
                        "url": (r[1] if len(r) > 1 else "") or "",
                        "comment_id": (r[2] if len(r) > 2 else "") or ""})
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] due_leads 失败: {e!r}", flush=True)
        return []
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _load_leads_by_ids(lead_ids: list) -> list[dict]:
    """按 id 显式取线索 (L2 即时查的三个 UI 触发点用)。"""
    ids = [int(i) for i in (lead_ids or []) if str(i).strip().isdigit()]
    if not ids:
        return []
    ensure_schema()
    c = _conn()
    try:
        ph = ",".join(["?"] * len(ids))
        rows = c.execute(f"SELECT id, url, comment_id FROM lead_pool "
                         f"WHERE id IN ({ph})", tuple(ids)).fetchall()
        return [{"id": _one(r), "url": (r[1] if len(r) > 1 else "") or "",
                 "comment_id": (r[2] if len(r) > 2 else "") or ""} for r in rows]
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] _load_leads_by_ids 失败: {e!r}", flush=True)
        return []
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def check_leads_now(lead_ids: list, dry_run: bool = False) -> dict:
    """**同步现查**指定线索 (不吃缓存) —— 三个 UI 触发点的原语:

      ① 列表页当前页批量 (100 条 = 1 请求)
      ② 点开/展开某条
      ③ 点"复制草稿/准备发送"前 (最后一道防撞墙, 价值最高)

    实现与 `refresh_leads` 同一套(同一个写回路径), 区别只在于**显式给 id**
    而不是按 TTL 挑。
    """
    leads = _load_leads_by_ids(lead_ids)
    if not leads:
        return {"leads": 0, "checked": 0, "explain": "无有效 lead_id"}
    res = refresh_leads(leads=leads, dry_run=dry_run)
    res["mode"] = "immediate"
    return res


def refresh_leads(limit: int = DEFAULT_LEAD_CHECK_LIMIT, scored_only: bool = False,
                  dry_run: bool = False, leads: list[dict] | None = None) -> dict:
    """L2 批量精确校验: 帖用 posts/ids、评论级线索用 comments/ids, 写回 lead_pool.thread_*。

    `leads` 传入时跳过 TTL 挑选 (供 `check_leads_now` 的即时查复用同一写回路径)。
    """
    from vibedollar_v2.pipeline.metrics import post_id_from_url
    leads = leads if leads is not None else due_leads(limit, scored_only)
    if not leads:
        return {"checked": 0, "leads": 0, "explain": "无可查线索 (全部 TTL 内)"}
    posts, comments = [], []
    m: dict[int, dict] = {}
    for l in leads:
        cid = (l.get("comment_id") or "").strip()
        if cid:
            comments.append(cid)
            m[l["id"]] = {"kind": "comment", "key": cid.lstrip("t1_")}
        else:
            pid = post_id_from_url(l.get("url") or "") or ""
            if not pid:
                continue
            posts.append(pid)
            m[l["id"]] = {"kind": "post", "key": pid}
    if not m:
        return {"checked": 0, "leads": len(leads), "explain": "无法从 url 解析 post_id"}
    st_posts = _fetch_ids("posts", posts) if posts else {}
    st_comments = _fetch_ids("comments", comments) if comments else {}
    # 重复触达: 同一条帖已交付给别的客户 → 该线索标 dup (避免两个客户回同一帖)
    dup: dict[str, int] = {}
    if not dry_run and leads:
        c = _conn()
        try:
            urls = [l["url"] for l in leads if l.get("url")]
            if urls:
                ph = ",".join(["?"] * len(urls))
                for r in c.execute(
                        "SELECT url, count(DISTINCT api_key) AS k FROM delivered_log "
                        f"WHERE url IN ({ph}) GROUP BY url", tuple(urls)).fetchall():
                    dup[str(r[0])] = int(r[1] or 0)
        except Exception as e:  # noqa: BLE001
            print(f"[sub_safety] dup 查询失败: {e!r}", flush=True)
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    checked = removed = locked = dupn = missing = 0
    url_by_id = {l["id"]: (l.get("url") or "") for l in leads}
    if not dry_run:
        c = _conn()
        try:
            for lid, mm in m.items():
                st = (st_posts if mm["kind"] == "post" else st_comments).get(mm["key"])
                if not st:
                    missing += 1
                    continue
                is_dup = dup.get(url_by_id.get(lid, ""), 0) > 1
                c.execute(
                    "UPDATE lead_pool SET thread_removed=?, thread_locked=?, "
                    "thread_archived=?, thread_over18=?, thread_stickied=?, "
                    "thread_distinguished=?, thread_dup_hit=?, thread_checked_at=now() "
                    "WHERE id=?",
                    (st["removed"], st["locked"], st["archived"], st["over18"],
                     st["stickied"], st["distinguished"],
                     ("dup_delivered" if is_dup else None), lid))
                checked += 1
                removed += 1 if st["removed"] else 0
                locked += 1 if st["locked"] else 0
                dupn += 1 if is_dup else 0
            c.commit()
        except Exception as e:  # noqa: BLE001
            try:
                c.rollback()
            except Exception:  # noqa: BLE001
                pass
            print(f"[sub_safety] refresh_leads 写回失败: {e!r}", flush=True)
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    return {"leads": len(leads), "checked": checked, "removed": removed,
            "locked": locked, "dup_delivered": dupn, "no_data": missing,
            "requests": (len(posts) + THREAD_CHECK_BATCH - 1) // THREAD_CHECK_BATCH
            + (len(comments) + THREAD_CHECK_BATCH - 1) // THREAD_CHECK_BATCH,
            "dry_run": bool(dry_run)}


# ── §5 P1 ④: 帖级正文可得性补测 (url → post_store 命中率, 见 §10.4) ────────

def body_availability() -> dict:
    """帖级线索的 url 能否映射回 post_store(正文) — 决定 `vibe_outreach_advice`
    对 97.7% 的帖级线索能不能拿到正文。读-only。"""
    ensure_schema()
    c = _conn()
    try:
        r = c.execute(
            "WITH l AS (SELECT id, substring(url from '/comments/([^/]+)') AS pid "
            "           FROM lead_pool "
            "           WHERE coalesce(comment_id,'') = '' AND url <> '') "
            "SELECT count(*) AS n, count(pid) AS parsed, count(p.post_id) AS hit "
            "FROM l LEFT JOIN (SELECT DISTINCT post_id FROM post_store) p "
            "  ON p.post_id = l.pid").fetchone()
        n = int(_one(r) or 0)
        parsed = 0
        hit = 0
        try:
            parsed = int(r[1] or 0)
            hit = int(r[2] or 0)
        except Exception:  # noqa: BLE001
            pass
        cre = c.execute("SELECT count(*) FROM lead_pool "
                        "WHERE coalesce(comment_id,'') <> ''").fetchone()
        cre = int(_one(cre) or 0)
        r2 = c.execute(
            "SELECT count(*), count(p.comment_id) FROM comment_store p "
            "WHERE p.comment_id IN (SELECT comment_id FROM lead_pool "
            "                       WHERE coalesce(comment_id,'') <> '')").fetchone()
        cre_hit = 0
        try:
            cre_hit = int(r2[1] or 0)
        except Exception:  # noqa: BLE001
            pass
        return {
            "post_level_leads": n,
            "post_id_parsed": parsed,
            "post_in_store": hit,
            "post_hit_rate": round(hit / n, 4) if n else None,
            "comment_level_leads": cre,
            "comment_in_store": cre_hit,
            "comment_hit_rate": round(cre_hit / cre, 4) if cre else None,
        }
    except Exception as e:  # noqa: BLE001
        print(f"[sub_safety] body_availability 失败: {e!r}", flush=True)
        return {"error": repr(e)}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


# ── CLI ────────────────────────────────────────────────────────────────────

def _arg(name: str, default=None):
    import sys
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        return True
    return default


def _main() -> int:
    import json
    import sys

    if "--sample" in sys.argv:
        subs = []
        if _arg("--sub"):
            subs = [str(_arg("--sub"))]
        elif _arg("--due"):
            subs = [d["sub"] for d in due_subs(int(_arg("--limit", "1") or 1))]
        if not subs:
            print(json.dumps({"error": "需要 --sub <name> 或 --due"}, ensure_ascii=False))
            return 2
        out = []
        for s in subs:
            st = sample_sub(s)
            if not st:
                out.append({"sub": s, "sampled": False, "why": "429/空样本"})
                continue
            if "--dry-run" not in sys.argv:
                upsert_safety(s, st)
            out.append({"sub": s, "sampled": True, **st})
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    if "--due" in sys.argv:
        print(json.dumps(due_subs(int(_arg("--limit", "20") or 20)),
                         ensure_ascii=False, indent=2, default=str))
        return 0

    if "--check-threads" in sys.argv:
        r = refresh_leads(limit=int(_arg("--limit", str(DEFAULT_LEAD_CHECK_LIMIT)) or 200),
                          scored_only=("--scored-only" in sys.argv),
                          dry_run=("--dry-run" in sys.argv))
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        return 0

    if "--body-availability" in sys.argv:
        print(json.dumps(body_availability(), ensure_ascii=False, indent=2, default=str))
        return 0

    if "--meta" in sys.argv:
        if _arg("--sub"):
            subs = [str(_arg("--sub"))]
        elif "--force" in sys.argv:
            subs = _anchor_subs(int(_arg("--limit", "200") or 200))   # 忽略 TTL 重取
        else:
            subs = [d["sub"] for d in due_subs(int(_arg("--limit", "20") or 20))]
        out = []
        for s in subs:
            m = sample_sub_meta(s)
            if not m:
                out.append({"sub": s, "meta": False, "why": "429/未匹配"})
                continue
            if "--dry-run" not in sys.argv:
                upsert_meta(s, m)
            out.append({"sub": s, "meta": True,
                        "gates": _gates(m),
                        "rules_len": len(m.get("rules_text") or "")})
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    if "--check-now" in sys.argv:
        ids = [x for x in str(_arg("--ids", "") or "").replace(" ", "").split(",") if x]
        r = check_leads_now(ids, dry_run=("--dry-run" in sys.argv))
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        return 0

    if "--view" in sys.argv:
        print(json.dumps(safety_view(str(_arg("--sub", "") or "")),
                         ensure_ascii=False, indent=2, default=str))
        return 0

    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
