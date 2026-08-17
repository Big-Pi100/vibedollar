#!/usr/bin/env python3
"""vibedollar v2 MCP 服务器 (v2.2 订阅模式, 2026-08-17)。

工具面 (11 个):
  vibe_register / vibe_verify / vibe_balance   — 计费 (复用 v1 成熟逻辑)
  vibe_reddit                                   — 实时检索: 输入产品→输出客户 (v2 管线)
  vibe_mark_leads / vibe_get_delivered          — 指标采集 (北极星)
  vibe_delivered                                — 已交付列表 (回访入口)
  vibe_subscribe / vibe_leads / vibe_list_subs / vibe_unsubscribe  — 订阅模式 (v2.2)

订阅模式 (v2.2): 用户订阅 product → 后台持续分析 Reddit → 线索积累 → vibe_leads 秒回。
  - vibe_reddit 保留 (实时检索与订阅并行, 共用月配额)
  - 后台有时间: 重试失败源/源波动时后台补偿
  - 用户只给 product, 系统自动完成分析

计费逻辑 (v1 移植): 两步注册 + 验证码防爆破 + credit/leads 配额。
"""
import os
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from fastmcp import FastMCP
from fastmcp.server import Context
from fastmcp.server.dependencies import CurrentHeaders

mcp = FastMCP("vibedollar-v2")

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
# DB 路径: 生产用 VIBEDOLLAR_DB 环境变量覆盖 (与 v1 共用 /opt/vibedollar/data/mcp_store.db,
# 老用户 key/配额不丢); 本地默认 vibedollar_v2/data/mcp_store.db (隔离测试库)。
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(DATA_DIR / "mcp_store.db")))
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# ── 权限/配额 (方案定稿) ──────────────────────────────
TIER_LIMITS = {
    "free":    {"max_results": 3,   "delivered_scope": "demo"},
    "starter": {"max_results": 20,  "delivered_scope": "800/mo"},
    "pro":     {"max_results": 50,  "delivered_scope": "3000/mo"},
}
PIPELINE_DEADLINE = 50.0  # 全流程上限 (M3 30s + 搜索 15s + 打分余量)
SEARCH_DEADLINE = 40.0    # 搜索阶段独立上限 (v2: M3/M-sub 不占搜索预算)

# ── 订阅模式 (v2.2: product 监控订阅) ──────────────────
SUB_LIMITS = {"free": 1, "starter": 5, "pro": 20}  # 每档最大订阅数


def _init_db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""CREATE TABLE IF NOT EXISTS api_keys (
        api_key TEXT PRIMARY KEY, email TEXT, credit_usd REAL DEFAULT 0,
        created_at TEXT, status TEXT DEFAULT 'active', tier TEXT DEFAULT 'free')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS verification_codes (
        email TEXT PRIMARY KEY, code TEXT, created_at TEXT, verified INTEGER DEFAULT 0,
        attempts INTEGER DEFAULT 0, locked_until TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, api_key TEXT, url TEXT, ts TEXT,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        outcome TEXT DEFAULT '', marked_at TEXT DEFAULT '',
        revisit_count INT DEFAULT 0, last_revisit TEXT DEFAULT '')""")
    # ── 订阅模式 (v2.2: product 监控订阅) ──
    conn.execute("""CREATE TABLE IF NOT EXISTS product_subs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL,
        product TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TEXT,
        last_run_at TEXT DEFAULT '',
        last_run_n INTEGER DEFAULT 0,
        total_leads INTEGER DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS lead_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL,
        api_key TEXT NOT NULL,
        url TEXT NOT NULL,
        title TEXT DEFAULT '',
        subreddit TEXT DEFAULT '',
        score INTEGER DEFAULT 0,
        reason TEXT DEFAULT '',
        intent TEXT DEFAULT '',
        status TEXT DEFAULT 'new',
        created_at TEXT,
        delivered_at TEXT DEFAULT '',
        UNIQUE(sub_id, url))""")
    conn.commit()
    return conn


def _extract_key(headers: Mapping[str, str] | None) -> str:
    auth = (headers or {}).get("Authorization", "") or (headers or {}).get("authorization", "")
    return auth.replace("Bearer ", "").strip() if auth else ""


def _require_auth(headers: Mapping[str, str]) -> str:
    key = _extract_key(headers)
    if not key:
        raise ValueError("missing API key (Authorization: Bearer <key>)")
    return key


# ── 计费 (v1 移植) ──────────────────────────────────
@mcp.tool()
def vibe_register(email: str) -> dict:
    """注册: 发送 6 位邮箱验证码 (无鉴权)。验证通过后由 vibe_verify 发放 API key。

    两步注册防滥用: register 只发码, verify 才发 key。
    """
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return {"ok": False, "error": "Invalid email"}
    conn = _init_db()
    try:
        code = f"{secrets.randbelow(1000000):06d}"
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO verification_codes (email, code, created_at) VALUES (?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET code=?, created_at=?, attempts=0, "
            "locked_until=''", (email, code, now, code, now))
        conn.commit()
        print(f"[register] {email} code={code}")  # v2 本地: 打印验证码 (生产走邮件)
        return {"ok": True, "status": "pending", "email": email,
                "message": "verification code sent"}
    finally:
        conn.close()


@mcp.tool()
def vibe_verify(email: str, code: str) -> dict:
    """用邮箱验证码完成注册: 发放 API key (Free 档, 不送余额)。"""
    email = email.strip().lower()
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT code, created_at, verified, attempts, locked_until "
            "FROM verification_codes WHERE email=?", (email,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid or expired code"}
        stored, created, verified, attempts, locked = row
        if verified:
            return {"ok": False, "error": "already registered"}
        if locked and locked > time.strftime("%Y-%m-%d %H:%M:%S"):
            return {"ok": False, "error": "too many attempts, try again later"}
        if code != stored or (time.time() - time.mktime(
                time.strptime(created, "%Y-%m-%d %H:%M:%S")) > 600):
            new_attempts = attempts + 1
            locked_until = ""
            if new_attempts >= 5:
                locked_until = time.strftime("%Y-%m-%d %H:%M:%S",
                                             time.localtime(time.time() + 900))
            conn.execute(
                "UPDATE verification_codes SET attempts=?, locked_until=? WHERE email=?",
                (new_attempts, locked_until, email))
            conn.commit()
            return {"ok": False, "error": "invalid or expired code"}
        # 通过 → 发 key
        api_key = "vibedollar_" + secrets.token_hex(24)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT OR IGNORE INTO api_keys (api_key, email, created_at, status, tier) "
            "VALUES (?,?,?,?,?)", (api_key, email, now, "active", "free"))
        conn.execute("UPDATE verification_codes SET verified=1 WHERE email=?", (email,))
        conn.commit()
        return {"ok": True, "api_key": api_key, "credit_usd": 0.0, "tier": "free",
                "email": email}
    finally:
        conn.close()


@mcp.tool()
def vibe_balance(headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """查余额/配额 (鉴权)。"""
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT credit_usd, tier FROM api_keys WHERE api_key=? AND status='active'",
            (key,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid API key"}
        delivered = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=?", (key,)).fetchone()[0]
        # 当月已消耗 (quota_used — 复测报告 3.3: 客户端自助查看当月用量)
        month_prefix = time.strftime("%Y-%m")
        quota_used = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
            (key, month_prefix + "%")).fetchone()[0]
        limits = TIER_LIMITS.get(row[1], TIER_LIMITS["free"])
        return {"ok": True, "credit_usd": row[0], "tier": row[1],
                "delivered_count": delivered, "delivered_month": quota_used,
                "max_results": limits["max_results"],
                "quota": limits["delivered_scope"], "quota_used": quota_used}
    finally:
        conn.close()


# ── 核心: vibe_reddit (v2 管线) ────────────────────
@mcp.tool()
def vibe_reddit(
    product: str = "",
    max_results: int = 5,
    keywords: list[str] | None = None,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """输入产品 → 输出客户 (v2 核心)。

    分析 Reddit 内容, 找出正在讨论你产品所解决问题的人。
    返回每条线索的相关性评分、意图等级和理由。

    Args:
        product: 产品/业务描述 (如 "lawn care scheduling app")
        max_results: 期望返回线索数
        keywords: 可选直搜词 (高级用法, 指定感兴趣的话题词)
    """
    import sys
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT.parent))  # v1 pipeline 基础设施 (llm/scorer/config)

    from pipeline.config import Config
    from pipeline.llm_scorer import batch_score
    from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
    from vibedollar_v2.pipeline.modules.reddit_collector import (
        collect_multi_source, exclude_delivered, DEFAULT_DEADLINE,
    )
    from vibedollar_v2.pipeline.providers.anysearch_provider import AnySearchProvider
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from vibedollar_v2.pipeline.providers.prowlo_provider import ProwloProvider

    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid API key"}
        tier = row[0]
        # 月交付配额校验 (阶段 3: Starter 800 / Pro 3000 / Free demo, 防超卖)
        quota_str = TIER_LIMITS.get(tier, TIER_LIMITS["free"])["delivered_scope"]
        if quota_str.endswith("/mo"):
            qty = int(quota_str.split("/")[0])
            month_prefix = time.strftime("%Y-%m")
            used = conn.execute(
                "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
                (key, month_prefix + "%")).fetchone()[0]
            if used >= qty:
                return {"ok": False, "error": f"月配额已用完 ({used}/{qty}) — 请升级套餐"}
    finally:
        conn.close()
    cap = TIER_LIMITS.get(tier, TIER_LIMITS["free"])["max_results"]
    max_results_eff = min(max_results, cap)

    cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT.parent / "prompts")
    t0 = time.time()

    # [1] M3 扩词 + [1.5] M-sub 扩 sub (v2.1: 并行 — 两者只依赖 product, 互不依赖)
    from concurrent.futures import ThreadPoolExecutor
    if not keywords:
        from pipeline.modules.hypothesis_generator import generate_search_keywords_with_angles

        # A/B 分流 (阶段 2.4): product 稳定哈希 — 同产品永远同版本 (对比干净, 跨进程稳定)
        import hashlib
        prompt_version = "B" if (int(hashlib.md5(product.encode()).hexdigest(), 16) % 2 == 0) else "A"

        def _m3():
            return generate_search_keywords_with_angles(product, cfg, prompt_version=prompt_version)

        def _msub():
            return expand_subreddits(product, None, cfg)

        with ThreadPoolExecutor(max_workers=2) as ex:
            f_m3 = ex.submit(_m3)
            f_msub = ex.submit(_msub)
            kw_angles = f_m3.result(timeout=90)
            subs = f_msub.result(timeout=90)
        keywords = [x["kw"] for x in kw_angles][:10]
    else:
        # keywords 模式: 跳过 M3, M-sub 用 keywords 拼接输入
        subs = expand_subreddits(product, keywords, cfg)
    print(f"[v2-diag] M3 {len(keywords)} 词 + M-sub {len(subs)} subs @ {time.time()-t0:.0f}s (并行)")

    # [2] 多源搜索 (配置驱动, 可插拔; 顺序=优先级: 快→慢, 保证 budget 内都有机会)
    providers = []
    providers.append(ArcticShiftProvider())   # 快(4s)稳定出候选
    providers.append(AnySearchProvider())     # 慢(5s/词)但准 — 主力
    if os.getenv("PROWLO_KEY"):
        providers.append(ProwloProvider())    # 看运气, 有时间就跑
    posts, meta = collect_multi_source(
        keywords, providers, max_results=max_results_eff, sub_anchors=subs,
        deadline=time.time() + SEARCH_DEADLINE)  # v2: 搜索独立计时 (M3/M-sub 不占搜索预算)
    print(f"[v2-diag] 搜索 {len(posts)} 候选 @ {time.time()-t0:.0f}s | {meta.get('source_stats')}")

    # [2.3] 反馈记录 (阶段 2: 词+sub 返回率, 排除前有帖=池耗尽不降分)
    try:
        from vibedollar_v2.pipeline.feedback import record_kw, record_sub
        pool_empty = len(posts) == 0
        # 词 → angle 映射 (M3 返回 A:/B: 版本标记 — A/B 对比依赖它)
        kw_angle_map = {x["kw"]: x.get("angle", "") for x in kw_angles}
        for kw in keywords:
            record_kw(kw, kw_angle_map.get(kw, ""),
                      hit=len(posts) // max(1, len(keywords)), pool_empty=pool_empty)
        for s in subs:
            record_sub(s["sub"], hit=len(posts) // max(1, len(subs)), pool_empty=pool_empty)
    except Exception as _e:
        print(f"[v2-diag] 反馈记录跳过: {_e}")

    # [2.5] 排除已交付 (前移)
    conn = _init_db()
    try:
        delivered_rows = conn.execute(
            "SELECT url FROM delivered_log WHERE api_key=?", (key,)).fetchall()
        delivered = {r[0] for r in delivered_rows}
    finally:
        conn.close()
    remaining = exclude_delivered(posts, delivered)

    # [2.4] 源健康监控 (阶段 3: 各源 ok/n/t + 熔断状态更新)
    try:
        from vibedollar_v2.pipeline.monitoring import record_source_stats, update_circuit
        record_source_stats(product, meta.get("source_stats"))
        for src, s in (meta.get("source_stats") or {}).items():
            # v3.1: n=0 且 t>0 (真调用了但空) → 算失败 (空源也熔断, 防白等)
            #       熔断跳过 (t=0.0) → 不算 (避免无限计败)
            ok = bool(s.get("ok")) and (s.get("n", 0) > 0 or s.get("t", 0) == 0.0)
            update_circuit(src, ok)
    except Exception as _e:
        print(f"[v2-diag] 健康记录跳过: {_e}")

    # 够量提前终止已由 collect 内处理; 剩余空 → 直接返回
    if not remaining:
        return {"ok": True, "data": {"posts": [], "count": 0,
                "source_status": "exhausted",
                "source_detail": "当前没有新的相关讨论", "report": {}},
                "cost_usd": 0.0}

    # [3] LLM 动态打分 (v3.1: 候选>30 时按启发式预截断 — 78条打分173s超时→全丢的修复)
    MAX_SCORE_BATCH = 30  # 打分预算内最大条数 (60s 内 batch 可完成, 保证有交付)
    if len(remaining) > MAX_SCORE_BATCH:
        # 启发式: score+comments 降序 (高互动更可能是线索), 截断到 MAX_SCORE_BATCH
        remaining = sorted(
            remaining, key=lambda p: (p.score or 0) + (p.comments_count or 0), reverse=True
        )[:MAX_SCORE_BATCH]
    items = [{"id": i, "text": f"{p.title}\n{p.body}"} for i, p in enumerate(remaining)]
    scores = batch_score(items, product, cfg, timeout=60) or {}
    print(f"[v2-diag] 打分 {len(scores)} 条 @ {time.time()-t0:.0f}s (输入 {len(items)})")

    # [4] 排序/过滤 → 交付
    keep = [(i, s) for i, s in scores.items() if s.get("score", 0) >= 20]
    keep.sort(key=lambda x: -x[1]["score"])

    # [3.5] eval_pool 蒸馏 (阶段 3: 全部候选入训练集, 供规则追赶 P3)
    try:
        from vibedollar_v2.pipeline.monitoring import eval_add
        all_items = [{"id": i, "title": p.title, "url": p.url, "body": p.body}
                     for i, p in enumerate(remaining)]
        eval_add(product, all_items, scores)
    except Exception as _e:
        print(f"[v2-diag] eval_pool 跳过: {_e}")

    posts_out = []
    conn = _init_db()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        for i, s in keep[:max_results_eff]:
            p = remaining[i]
            posts_out.append({
                "title": p.title, "url": p.url, "subreddit": p.subreddit,
                "score": s.get("score", 0), "reason": s.get("reason", ""),
                "intent": {"level": "strong" if s.get("score", 0) >= 60 else "medium"},
            })
            conn.execute(
                "INSERT OR IGNORE INTO delivered_log (api_key, url, title, subreddit, ts) "
                "VALUES (?,?,?,?,?)", (key, p.url, p.title, p.subreddit, now))
        conn.commit()
    finally:
        conn.close()

    return {"ok": True, "data": {"posts": posts_out, "count": len(posts_out),
            "source_status": "ok", "source_detail": f"分析 {len(posts)} 条讨论, 找到 {len(posts_out)} 条相关线索"},
            "cost_usd": round((time.time() - t0) * 0.00002, 6)}


# ── 指标采集 (v2 新增) ─────────────────────────────
@mcp.tool()
def vibe_mark_leads(
    lead_ids: list[int],
    outcome: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """标记线索结果 (北极星"有效线索率"数据源)。

    outcome: valid (有效/行动) | invalid (无效) | contacted (已触达)
    """
    key = _require_auth(headers)
    from vibedollar_v2.pipeline.metrics import mark_leads
    return mark_leads(key, lead_ids, outcome)


@mcp.tool()
def vibe_get_delivered(
    lead_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """单条已交付线索详情 (回访率埋点: 仅详情级调用记回访, 防翻页虚高)。"""
    key = _require_auth(headers)
    from vibedollar_v2.pipeline.metrics import get_delivered_detail
    d = get_delivered_detail(key, lead_id)
    if not d:
        return {"ok": False, "error": "lead not found or not yours"}
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_delivered(
    limit: int = 50,
    offset: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """已交付线索列表 (回访入口, 列表级不记回访防虚高)。"""
    key = _require_auth(headers)
    sys.path.insert(0, str(ROOT))
    from vibedollar_v2.pipeline.metrics import list_delivered
    return {"ok": True, "data": list_delivered(key, limit, offset)}


# ── 订阅模式 (v2.2: product 监控订阅) ──────────────────
@mcp.tool()
def vibe_subscribe(
    product: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """订阅一个产品监控 — 后台持续分析 Reddit, 线索自动积累, 随时 vibe_leads 秒回。

    用户只给 product (如 "lawn care scheduling app"), 系统自动完成分析。
    创建后立即开始, 之后每天持续运行。

    消耗现有配额: vibe_leads 领取线索时计入月配额 (与 vibe_reddit 共用)。
    """
    key = _require_auth(headers)
    product = product.strip()
    if not product or len(product) < 3:
        return {"ok": False, "error": "product 描述太短 (至少 3 字符)"}

    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid API key"}
        tier = row[0]

        # 订阅数上限校验
        sub_limit = SUB_LIMITS.get(tier, 0)
        active_count = conn.execute(
            "SELECT COUNT(*) FROM product_subs WHERE api_key=? AND status='active'",
            (key,)).fetchone()[0]
        if active_count >= sub_limit:
            return {"ok": False, "error": f"订阅数已达上限 ({active_count}/{sub_limit}), 请升级套餐"}

        # 重复订阅检查 (同一 product 不允许重复)
        dup = conn.execute(
            "SELECT id FROM product_subs WHERE api_key=? AND product=? AND status='active'",
            (key, product)).fetchone()
        if dup:
            return {"ok": False, "error": f"已订阅此产品 (id={dup[0]})", "subscription_id": dup[0]}

        # 创建订阅
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = conn.execute(
            "INSERT INTO product_subs (api_key, product, status, created_at) VALUES (?,?,?,?)",
            (key, product, "active", now))
        sub_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    # 立即触发后台搜索 (非阻塞)
    from sub_backend import trigger_immediate
    trigger_immediate(sub_id, product, key)

    return {
        "ok": True,
        "subscription_id": sub_id,
        "product": product,
        "message": "订阅创建成功, 后台正在搜索线索。几分钟后用 vibe_leads 查看。",
    }


@mcp.tool()
def vibe_leads(
    subscription_id: int,
    limit: int = 20,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """领取订阅线索 — 秒回已积累的潜在客户线索。

    领取后计入月配额 (与 vibe_reddit 共用)。
    系统持续跟踪, 线索自动积累, 随时领取。
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid API key"}
        tier = row[0]

        # 验证订阅归属
        sub = conn.execute(
            "SELECT id, product, status FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not sub:
            return {"ok": False, "error": "订阅不存在或不属于你"}
        if sub[2] != "active":
            return {"ok": False, "error": f"订阅状态为 {sub[2]}, 无法领取"}

        # 月配额校验
        quota_str = TIER_LIMITS.get(tier, TIER_LIMITS["free"])["delivered_scope"]
        if quota_str.endswith("/mo"):
            qty = int(quota_str.split("/")[0])
            month_prefix = time.strftime("%Y-%m")
            used = conn.execute(
                "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
                (key, month_prefix + "%")).fetchone()[0]
            remaining_quota = qty - used
            if remaining_quota <= 0:
                return {"ok": False, "error": f"月配额已用完 ({used}/{qty}) — 请升级套餐"}
        elif quota_str == "demo":
            remaining_quota = TIER_LIMITS["free"]["max_results"]
        else:
            remaining_quota = limit

        # 单次上限
        cap = TIER_LIMITS.get(tier, TIER_LIMITS["free"])["max_results"]
        fetch_n = min(limit, cap, remaining_quota)

        # 取 new 线索
        leads = conn.execute(
            "SELECT id, url, title, subreddit, score, reason, intent, created_at "
            "FROM lead_pool WHERE sub_id=? AND api_key=? AND status='new' "
            "ORDER BY score DESC LIMIT ?",
            (subscription_id, key, fetch_n)).fetchall()

        if not leads:
            pool_count = conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
                (subscription_id,)).fetchone()[0]
            return {"ok": True, "data": {"posts": [], "count": 0,
                    "source_status": "waiting" if pool_count == 0 else "exhausted",
                    "message": "暂无新线索, 后台正在搜索中, 请稍后查看" if pool_count == 0
                    else "所有线索已领取, 等待后台下次搜索"},
                    "cost_usd": 0.0}

        # 领取: new → delivered + 计入 delivered_log
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        posts_out = []
        for lid, url, title, subreddit, score, reason, intent, created in leads:
            posts_out.append({
                "id": lid, "title": title, "url": url, "subreddit": subreddit,
                "score": score, "reason": reason, "intent": {"level": intent},
                "found_at": created,
            })
            conn.execute(
                "UPDATE lead_pool SET status='delivered', delivered_at=? WHERE id=?",
                (now, lid))
            conn.execute(
                "INSERT OR IGNORE INTO delivered_log (api_key, url, title, subreddit, ts) "
                "VALUES (?,?,?,?,?)", (key, url, title, subreddit, now))
        conn.commit()

        return {"ok": True, "data": {"posts": posts_out, "count": len(posts_out),
                "source_status": "ok",
                "source_detail": f"本次领取 {len(posts_out)} 条, 还有 {pool_count_after(conn, subscription_id)} 条未领取",
                "subscription_id": subscription_id, "product": sub[1]},
                "cost_usd": 0.0}
    finally:
        conn.close()


def pool_count_after(conn, sub_id):
    """辅助: 获取池中剩余 new 数"""
    return conn.execute(
        "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
        (sub_id,)).fetchone()[0]


@mcp.tool()
def vibe_list_subs(
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """列出我的所有产品订阅及线索积累状态。"""
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid API key"}

        subs = conn.execute(
            "SELECT id, product, status, created_at, last_run_at, last_run_n, total_leads "
            "FROM product_subs WHERE api_key=? ORDER BY id DESC", (key,)).fetchall()
        result = []
        for sid, product, status, created, last_run, last_n, total in subs:
            new_count = conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
                (sid,)).fetchone()[0]
            result.append({
                "id": sid, "product": product, "status": status,
                "created_at": created, "last_run_at": last_run,
                "last_run_new": last_n, "total_leads": total,
                "new_leads": new_count,
            })
        return {"ok": True, "data": {"subscriptions": result, "count": len(result)}}
    finally:
        conn.close()


@mcp.tool()
def vibe_unsubscribe(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """取消产品订阅 (已积累的线索保留, 系统停止持续跟踪)。"""
    key = _require_auth(headers)
    conn = _init_db()
    try:
        sub = conn.execute(
            "SELECT id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not sub:
            return {"ok": False, "error": "订阅不存在或不属于你"}
        conn.execute(
            "UPDATE product_subs SET status='cancelled' WHERE id=?", (subscription_id,))
        conn.commit()
        return {"ok": True, "message": f"订阅 {subscription_id} 已取消, 已有线索保留"}
    finally:
        conn.close()


def main():
    import sys as _sys
    # 兼容旧调用: python mcp_server.py http  (本地测试, 0.0.0.0:8770)
    if "http" in _sys.argv[1:] and not any(a.startswith("--") for a in _sys.argv[1:]):
        _init_db()
        from sub_backend import start_backend
        start_backend()
        mcp.run(transport="http", host="0.0.0.0", port=8770)
        return

    # 生产参数 (与 v1 同风格, systemd unit 复用):
    #   python mcp_server.py --transport http --host 127.0.0.1 --port 8769
    #                          [--cors-origins https://vibedollar.net]
    import argparse
    parser = argparse.ArgumentParser(description="vibedollar v2 MCP Server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                        help="MCP 传输模式: stdio | http (生产: cloudflared 隧道转发)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="HTTP 模式监听地址(默认 127.0.0.1, 勿暴露公网)")
    parser.add_argument("--port", type=int, default=8769, help="HTTP 模式监听端口")
    parser.add_argument("--cors-origins", default="",
                        help="允许的浏览器来源(逗号分隔, 如 --cors-origins https://vibedollar.net)。"
                             "不传=不启用 CORS (agent 链路零回归)。")
    args = parser.parse_args()

    if args.transport == "http":
        _init_db()  # 确保表存在 (后台线程启动前)
        from sub_backend import start_backend
        start_backend()  # 订阅后台线程 (每天一次管线)
        if args.cors_origins.strip():
            # 网页自助链路: CORS middleware 应答浏览器 preflight
            from starlette.middleware import Middleware
            from starlette.middleware.cors import CORSMiddleware
            import uvicorn
            cors_origins = [o.strip() for o in args.cors_origins.split(",") if o.strip()]
            app = mcp.http_app(
                middleware=[Middleware(
                    CORSMiddleware,
                    allow_origins=cors_origins,
                    allow_methods=["GET", "POST", "OPTIONS"],
                    allow_headers=["*"],
                    expose_headers=["mcp-session-id"],
                    allow_credentials=False,
                )]
            )
            uvicorn.run(app, host=args.host, port=args.port)
        else:
            mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
