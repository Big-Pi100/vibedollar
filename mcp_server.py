#!/usr/bin/env python3
# ⚠️ 废弃 (2026-08-25 Review 7 标注): v1 MCP 计费版 — 无 PG 适配,
# 写 SQLite (分裂风险) — 生产部署的是 vibedollar_v2/mcp_server.py
# (v2, --transport http --port 8769)。禁止手动启动本文件。
"""vibedollar MCP Server — 需求发现数据服务

商业模式: BYOK (用户自带LLM), vibedollar 卖数据端点
核心工具全部零 LLM 依赖 (读知识库 + AnySearch)

鉴权方式 (v1.1 起): api_key 不再作为工具参数明文传入,
改为 HTTP Header 鉴权 —— 客户端配置 `Authorization: Bearer <api_key>`,
服务端从当前请求头读取 key (兼容备选 `Api-Key: <key>` header)。

定价方案 (v1.2 起, 用户拍板; v3.4.6 实际 TIERS; v1.4 纯付费: 注册不送钱, 无免费档;
v1.6 免费档配额彻底归零: free 仅作"未订阅/未充值"状态, 0 额度, 必须付费才能用数据工具;
v2.3 vibe_cases 并入 vibe_knowledge: 候选池案例由 vibe_knowledge.candidates 返回):
  Starter  $39/mo   800 线索/月 (v2.7: 500→800, 折算 $0.049<按量 $0.05), knowledge 不限(limit≤20 全量明细), 全量明细, 60 req/min
  Pro      $79/mo   3000 线索/月, knowledge 不限(limit≤50 全量明细), 全量明细, 120 req/min
  钱包充值: $1 额度 (Creem $1.00 / 微信 ¥0.01, 每人限一次) 用于 reddit 超量扣费 $0.05/次。
  支付渠道: 微信支付 Native 扫码(国内) + Creem(海外); subscriptions 表记录订阅。
  free 档调用: 0 配额 → 一律走超量扣费 (reddit $0.05/条线索, knowledge $0.05/次);
    0 配额 + 0 余额 → 返回 "Insufficient credit — please top up" 引导充值/订阅。

用法:
    python mcp_server.py [--transport stdio|http] [--host HOST] [--port PORT]

工具:
    vibe_register(email)                    注册: 发送邮箱验证码 (无鉴权, 验证前不发 key)
    vibe_verify(email, code)                邮箱验证: 发放 API key (无鉴权; 注册不送钱)
    vibe_balance()                          查余额/tier/配额余量 (需 Authorization header)
    vibe_knowledge(product_type, min_revenue, limit)  知识库查询+新发现候选 (需 header, 订阅档内可用)
    vibe_reddit(keywords, max_results)      Reddit 搜索+需求论证报告 (订阅档内可用, 超量 $0.05/次, 需 header)
"""

import calendar
import hashlib
import logging
import re
import secrets
import sqlite3
import sys
import time
import unicodedata
import os  # v3.0 (P1): LLM 打分读 DEEPSEEK_API_KEY
import json  # v3.3 (召回诊断): recall_trace 保存扩展词+结果
from pathlib import Path
from typing import Any, Mapping

# Ensure project root on sys.path so `pipeline` package is importable
# when running `python mcp_server.py` from anywhere.
PROJECT_ROOT = Path(__file__).parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastmcp import FastMCP  # noqa: E402
from fastmcp.server.dependencies import CurrentHeaders  # noqa: E402

from pipeline.signal_lexicon import SIGNAL_CATEGORY_IDS, category_lookup, match_signals  # noqa: E402

from mailer import send_api_key_email, send_verification_code  # noqa: E402 — 注册验证码/API key 通知 (SMTP 配置从 env 读, 未配置返回 False 降级)

logger = logging.getLogger(__name__)

# ── 鉴权与计费 ──────────────────────────────────────────────
API_KEY_PREFIX = "vibedollar_"
FREE_CREDIT_USD = 0.0          # v1.3 起注册不送钱; 额度改为「付 $0.01（或 ¥0.01）解锁 $1」（Welcome Credit, 由 internal_api.add_credit 入账）
VERIFICATION_TTL_MINUTES = 10  # 注册验证码有效期 (分钟)
VERIFICATION_TTL_SECONDS = VERIFICATION_TTL_MINUTES * 60
VERIFY_MAX_FAILURES = 5               # 验证码连续错误次数阈值, 达阈值锁定 (防暴力破解)
VERIFY_LOCKOUT_SECONDS = 15 * 60      # 锁定持续时间: 15 分钟
VERIFY_RATE_LIMIT_MAX = 10            # 限速: 限速窗口内最多验证尝试次数
VERIFY_RATE_LIMIT_WINDOW_SECONDS = 60  # 限速窗口: 60 秒 (按 email, 内存计数)
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}  # Gmail 别名归一化适用域名 (local-part 中点号/+tag 同一收件箱)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")  # 注册邮箱格式 (宽松校验, 防明显非法输入)
COST_KNOWLEDGE = 0.0           # 知识库查询零成本
COST_REDDIT = 0.002            # Reddit 配额内成本核算用 (AnySearch 成本, 不扣用户钱包)
COST_REDDIT_OVERQUOTA_PER_LEAD = 0.05  # Reddit 超配额后按线索计费 $0.05/条 (v1.5 统一计量, 从钱包扣)
COST_AUX_CALL = 0.05           # knowledge 超配额后 $0.05/次 (辅助工具按次, 非线索)
OVERQUOTA_MAX_RESULTS = 5      # 超量时单次 max_results 硬上限（方案 B：限制单次返回量，防套利）
MAX_COMMENTS_PER_POST = 5      # 每帖评论数上限（现状 5，提为常量，超量线索 clamp 复用）
# ── 知识库 + 搜索补充 (v2.3: vibe_cases 并入 vibe_knowledge) ──
KNOWLEDGE_WEAK_MATCH_THRESHOLD = 3   # 知识库匹配数 < 3 视为弱命中 → 触发网络搜索补充
KNOWLEDGE_SEARCH_MAX_RESULTS = 5     # 搜索补充最大结果数 (受控, 单次最多 1 次 AnySearch)
KNOWLEDGE_CANDIDATE_MAX = 20         # 候选池未入库案例最大返回数
DB_PATH = Path(__file__).parent / "data" / "mcp_store.db"

# 缺少 header 时的统一错误信息 (工具返回 {"ok": false, "error": ...})
ERR_MISSING_KEY = "Missing API key — set 'Authorization: Bearer <key>' header"

# ── 定价档位 (集中配置, 避免散落硬编码) ──────────────────────
# leads_quota: vibe_reddit 当月潜在客户线索数 (1 帖子=1 线索, 1 评论=1 线索;
#              SUM(usage_log.leads_used) 计量 —— 卖什么计什么)
# aux_quota: knowledge 辅助次数 (None=不限; 0=零配额) —— 与线索解耦,
#            它是"市场验证/机会扫描"不是"潜在客户", 不占线索额度
# knowledge_view: aggregate=聚合视图(不导出全量明细) / full=全量明细
# knowledge_max_limit: knowledge 全量明细时 limit 上限 (free 用聚合视图固定 TOP3 摘要)
# rate_limit_rpm: 限速 (req/min) —— 本期仅配置预留, 限速中间件后续接入
# v1.6 纯付费落地 (用户拍板"免费档彻底清除"): free 档仅作"未订阅/未充值"状态占位,
#   配额全部归零 (leads_quota=0, aux_quota=0) —— 新用户注册后 0 额度, 任何数据工具
#   调用都走超量扣费通道 ($0.05/条线索 或 $0.05/次); 0 配额 + 0 余额 → 提示充值/订阅。
#   配额语义 (enforce 判定): None=不限 (Starter/Pro aux), 0=零配额 (free), >0=正常配额。
# v2.3 (vibe_cases 并入 vibe_knowledge): 候选池 (starter_story_businesses.json 未入库)
#   由 vibe_knowledge 的 candidates 字段返回, 不再单独计配额 —— 只保留 vibe_knowledge 辅助配额。
TIERS: dict[str, dict] = {
    "free": {
        "price_usd": 0.0,
        "leads_quota": 0,  # 0 = 零配额: 无免费线索, 必须付费 (订阅或充值) 才能用
        "aux_quota": {"vibe_knowledge": 0},  # 0 = 零配额: 无免费次数, 超量 $0.05/次
        "knowledge_view": "aggregate",
        "knowledge_max_limit": 3,
        "rate_limit_rpm": 10,
    },
    "starter": {
        "price_usd": 39.0,
        "leads_quota": 800,  # 800 个潜在客户线索/月 (v2.7: 500→800, 折算 $0.049<按量 $0.05, 订阅才有性价比)
        "aux_quota": {"vibe_knowledge": None},  # 不限
        "knowledge_view": "full",
        "knowledge_max_limit": 20,
        "rate_limit_rpm": 60,
    },
    "pro": {
        "price_usd": 79.0,
        "leads_quota": 3000,  # 3000 个潜在客户线索/月
        "aux_quota": {"vibe_knowledge": None},  # 不限
        "knowledge_view": "full",
        "knowledge_max_limit": 50,
        "rate_limit_rpm": 120,
    },
}

# 参与配额管理的工具 (vibe_balance 返回这些工具的配额余量)
QUOTA_TOOLS = ("vibe_knowledge", "vibe_reddit")

mcp = FastMCP(
    "vibedollar",
    instructions=(
        "vibedollar 需求发现数据服务。除 vibe_register 外, 所有工具都通过 HTTP "
        "请求头 `Authorization: Bearer <api_key>` 鉴权, 工具参数中不再传 api_key。"
        "先用 vibe_register(email) 获取邮箱验证码, 再用 vibe_verify(email, code) 完成注册拿到 key, "
        "然后把 key 配置到客户端的请求头里。"
        "Starter $39/mo 800 线索 (v2.7: 500→800); Pro $79/mo 3000 线索; 钱包充值 $1 额度 (Creem $1.00 / 微信 ¥0.01, 每人限一次) "
        "用于 reddit 超量扣费 $0.05/次; knowledge 订阅档内可用。"
        "每次调用响应带 quota 块 (used/limit/reset_in_days) 便于自助管理。"
        "核心工具零 LLM 依赖, 分析由调用方自己的模型完成 (BYOK)。"
    ),
)


def _db_connect() -> sqlite3.Connection:
    """统一 SQLite 连接 (P1-3 修复): busy_timeout=5s, 并发写不再抛 database is locked。

    所有 mcp_server 内部 DB 访问统一走此工厂 (裸 sqlite3.connect 的 timeout 默认
    就是 5s, 这里显式声明便于审查; 再补 PRAGMA busy_timeout=5000 双保险)。
    WAL 模式由 _init_db 一次性开启 (对库文件持久化, 幂等)。
    """
    conn = sqlite3.connect(str(DB_PATH), timeout=5)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _init_db() -> None:
    """初始化记账表: api_keys (key, email, credit_usd, created_at, status, tier),
    usage_log (id, key, tool, cost_usd, ts), subscriptions (预留结构)。

    幂等: CREATE TABLE IF NOT EXISTS + PRAGMA 检查老库缺列时 ALTER 迁移。
    P1-3 修复: 切 WAL (journal_mode 对库文件持久化, 幂等), 写不阻塞读,
    显著降低并发锁冲突 (internal_api._ensure_wal 也曾切 WAL, 这里双保险)。
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = _db_connect()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS api_keys (
        api_key TEXT PRIMARY KEY,
        email TEXT,
        credit_usd REAL DEFAULT 0,
        created_at TEXT,
        status TEXT DEFAULT 'active',
        tier TEXT DEFAULT 'free'
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS usage_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT,
        tool TEXT,
        cost_usd REAL,
        leads_used INTEGER DEFAULT 0,
        ts TEXT
    )""")
    # v2.2 深挖机制: 已交付帖子记录 (按 api_key 隔离) — 查询时排除已交付, 让用户持续挖新客户
    # v2.4: 加 title/subreddit 冗余 (用户资产, posts.db 清理后仍可查看已交付线索)
    conn.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL,
        url TEXT NOT NULL,
        title TEXT DEFAULT '',
        subreddit TEXT DEFAULT '',
        ts TEXT NOT NULL,
        UNIQUE(api_key, url)
    )""")
    # 存量表补列 (幂等: 已存在列则跳过)
    try:
        _cols = {r[1] for r in conn.execute("PRAGMA table_info(delivered_log)").fetchall()}
        if "title" not in _cols:
            conn.execute("ALTER TABLE delivered_log ADD COLUMN title TEXT DEFAULT ''")
        if "subreddit" not in _cols:
            conn.execute("ALTER TABLE delivered_log ADD COLUMN subreddit TEXT DEFAULT ''")
        conn.commit()
    except Exception:  # noqa: BLE001 — 迁移失败不影响启动
        pass
    # 邮箱验证 (v2.0 安全修复: 防批量注册滥用) —— 注册先发验证码, vibe_verify 通过后才建 api_keys
    # v2.1 安全修复 (防验证码暴力破解): fail_count=连续错误次数, locked_until=锁定截止时间 (空=未锁定)
    conn.execute("""CREATE TABLE IF NOT EXISTS email_verifications (
        email TEXT PRIMARY KEY,
        code TEXT,
        created_at TEXT,
        verified INTEGER DEFAULT 0,
        fail_count INTEGER DEFAULT 0,
        locked_until TEXT
    )""")
    # 幂等迁移: 老库补 leads_used 列 (线索配额计量)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(usage_log)")]
    if "leads_used" not in cols:
        conn.execute("ALTER TABLE usage_log ADD COLUMN leads_used INTEGER DEFAULT 0")
    # subscriptions: 支付渠道(如 Lemon Squeezy)本期不接入, 结构预留; 订阅档位手动置 tier
    conn.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT,
        tier TEXT,
        status TEXT DEFAULT 'active',
        provider TEXT,
        provider_sub_id TEXT,
        current_period_start TEXT,
        current_period_end TEXT,
        plan_price_usd REAL,
        created_at TEXT
    )""")
    # v2.8 (LLM 蒸馏数据管道): eval_pool — 线上真实查询返回的帖子+评论,
    # 供 LLM 补判 (ground truth) → 持续扩充训练集 (解决固定测试集过拟合)。
    # 不关联 api_key (隐私: 只存公开 Reddit 文本 + 用户 product 词)。
    conn.execute("""CREATE TABLE IF NOT EXISTS eval_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT,
        type TEXT,
        url TEXT,
        post_title TEXT,
        text_full TEXT,
        ts TEXT,
        llm_relevant INTEGER,
        llm_is_signal INTEGER,
        llm_score INTEGER,
        llm_reason TEXT,
        judged_ts TEXT,
        trained INTEGER DEFAULT 0
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_pool_judged ON eval_pool(llm_relevant)")
    # v3.1 (P2 扩词溯源反馈): 每查询记录 kw→angle + 结果相关度 → 低效角度溯源
    conn.execute("""CREATE TABLE IF NOT EXISTS expansion_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT,
        kw TEXT,
        angle TEXT,
        avg_relevant REAL,
        n_posts INTEGER,
        ts TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_fb_angle ON expansion_feedback(angle, ts)")
    # v3.3 (召回诊断): 完整保存扩展词+结果链路 (召回瓶颈分析)
    conn.execute("""CREATE TABLE IF NOT EXISTS recall_trace (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT,
        m3_kws TEXT,
        used_kws TEXT,
        db_hits_before_exclude INTEGER,
        source_status TEXT,
        returned_posts TEXT,
        returned_count INTEGER,
        delivered_count INTEGER,
        ts TEXT
    )""")
    # 幂等迁移: 老库 api_keys 无 tier 列时补列
    cols = [r[1] for r in conn.execute("PRAGMA table_info(api_keys)").fetchall()]
    if "tier" not in cols:
        conn.execute("ALTER TABLE api_keys ADD COLUMN tier TEXT DEFAULT 'free'")
    # 幂等迁移: 老库 email_verifications 缺 fail_count/locked_until 列时补列
    # (v2.1 验证码失败锁定; 参考上方 tier 列迁移写法, 重复执行安全)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(email_verifications)").fetchall()]
    if "fail_count" not in cols:
        conn.execute("ALTER TABLE email_verifications ADD COLUMN fail_count INTEGER DEFAULT 0")
    if "locked_until" not in cols:
        conn.execute("ALTER TABLE email_verifications ADD COLUMN locked_until TEXT")
    conn.commit()
    conn.close()


def _extract_key(headers: Any) -> str:
    """从 HTTP 请求头提取 API key, 返回 "" 表示未提供。

    优先解析 `Authorization: Bearer <key>`; 兼容备选 `Api-Key: <key>`。
    headers 支持:
      - dict (推荐小写键, 如 {"authorization": "Bearer xxxx"})
      - starlette Headers / Request (大小写不敏感, 经 .headers.get 取)
      - FastMCP CurrentHeaders() 注入的 dict (键已小写)
    非 dict 且无 .headers 属性时安全返回 ""。
    """
    if headers is None:
        return ""
    # Request/Context 等对象: 先取 .headers; 普通 dict 原样使用
    raw = getattr(headers, "headers", headers)
    try:
        get = raw.get
    except AttributeError:
        return ""

    auth = (get("authorization", "") or "").strip()
    if isinstance(auth, str) and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
        if key:
            return key

    # 备选: Api-Key header (部分 MCP 客户端只支持自定义 header)
    api_key = get("api-key", "") or ""
    if isinstance(api_key, str):
        return api_key.strip()
    return ""


def _auth(api_key: str) -> tuple[bool, str, float]:
    """校验 API key, 返回 (ok, message, remaining_credit)"""
    if not api_key or not api_key.startswith(API_KEY_PREFIX):
        return False, "Invalid API key format", 0.0
    conn = _db_connect()
    row = conn.execute(
        "SELECT credit_usd, status FROM api_keys WHERE api_key=?", (api_key,)
    ).fetchone()
    conn.close()
    if not row:
        return False, "Unknown API key", 0.0
    if row[1] != "active":
        return False, "API key disabled", 0.0
    return True, "ok", row[0]


def _auth_from_headers(headers: Any) -> tuple[bool, str, float]:
    """从请求头提取 key 并鉴权, 返回 (ok, message, remaining_credit)。

    未带 header 时返回 (False, "Missing API key...", 0.0)。
    """
    api_key = _extract_key(headers)
    if not api_key:
        return False, ERR_MISSING_KEY, 0.0
    return _auth(api_key)


def _get_tier(api_key: str) -> str:
    """查询 API key 的订阅档位 (free/starter/pro), 未知档位回落 free"""
    conn = _db_connect()
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    if not row or not row[0]:
        return "free"
    tier = row[0].strip().lower()
    return tier if tier in TIERS else "free"


def _is_paid_user(api_key: str) -> bool:
    """付费状态判定: 已订阅 (starter/pro) 或钱包有余额 (>0) 均视为付费用户。

    v1.6 纯付费语义: 无"免费档", 注册未付费用户 0 额度;
    付费用户 (充值或订阅) 才有权看 knowledge 全量明细。
    """
    if _get_tier(api_key) in ("starter", "pro"):
        return True
    conn = _db_connect()
    row = conn.execute("SELECT credit_usd FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return bool(row and (row[0] or 0) > 0)


# ── 配额 ────────────────────────────────────────────────────


def _month_start() -> str:
    """当月 1 号 00:00 的时间戳 (与 usage_log.ts 格式一致: %Y-%m-%dT%H:%M:%S)"""
    now = time.localtime()
    return time.strftime("%Y-%m-01T00:00:00", now)


def _days_until_next_month() -> int:
    """距下月 1 号 00:00 的剩余天数 (至少 1, 用于 quota.reset_in_days)"""
    now = time.localtime()
    days_in_month = calendar.monthrange(now.tm_year, now.tm_mon)[1]
    return max(1, days_in_month - now.tm_mday + 1)


def _month_usage(api_key: str, tool: str) -> int:
    """当月 (1 号起) 该工具已消耗量 (基于 usage_log)。

    - vibe_reddit: SUM(leads_used) = 已消耗的潜在客户线索数 (1 帖子/1 评论 = 各 1 线索)
    - knowledge: COUNT(*) = 辅助调用次数
    """
    conn = _db_connect()
    if tool == "vibe_reddit":
        row = conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log WHERE api_key=? AND tool=? AND ts >= ?",
            (api_key, tool, _month_start()),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM usage_log WHERE api_key=? AND tool=? AND ts >= ?",
            (api_key, tool, _month_start()),
        ).fetchone()
    conn.close()
    return int(row[0]) if row else 0


def _quota_info(api_key: str, tool: str) -> dict:
    """某工具的当月配额信息 {used, limit, reset_in_days}。

    - vibe_reddit: limit = TIERS.leads_quota (潜在客户线索数; 0=零配额), used = 当月已耗线索数
    - knowledge: limit = TIERS.aux_quota[tool] (辅助次数; None=不限→展示 0,
      0=零配额), used = 当月次数
    注意: limit 仅用于对外展示 (vibe_balance / 工具响应 quota 块);
    是否超限由 _enforce_quota 直接读 TIERS 原始值判定 (区分 0=零配额 与 None=不限)。
    """
    tier = _get_tier(api_key)
    tcfg = TIERS.get(tier, {})
    if tool == "vibe_reddit":
        limit = tcfg.get("leads_quota", 0) or 0
    else:
        limit = tcfg.get("aux_quota", {}).get(tool)  # None = 不限
        if limit is None:
            limit = 0  # 展示 0 (Starter/Pro aux 不限; 与旧版一致)
    used = _month_usage(api_key, tool)
    return {"used": used, "limit": limit, "reset_in_days": _days_until_next_month()}


def _enforce_quota(api_key: str, tool: str) -> tuple[bool, str, dict]:
    """配额校验: 当月使用量 < 配额则放行, 否则返回超限错误。

    返回 (ok, message, quota_info); message 为空表示放行。
    配额语义 (v1.6 免费档归零):
      - limit=None: 不限 (Starter/Pro 的 knowledge)
      - limit=0: 零配额, 任何调用直接超限 (free 档归零 → 走超量扣费通道)
      - limit>0: 当月 used >= limit 超限
    判定直接读 TIERS 原始值 (不依赖 _quota_info 的展示 limit, 因 0 有"零配额"与
    "不限展示"两种含义)。
    超限错误: "quota_exceeded: <tool> <used>/<limit> used, reset in X days,
    upgrade or pay $0.05/call" (reddit 线索超限走 $0.05/次扣费通道, 由工具自行处理)。
    """
    tier = _get_tier(api_key)
    tcfg = TIERS.get(tier, {})
    if tool == "vibe_reddit":
        limit_raw = tcfg.get("leads_quota", 0)  # None=不限, 0=零配额
    else:
        limit_raw = tcfg.get("aux_quota", {}).get(tool)  # None=不限, 0=零配额
    q = _quota_info(api_key, tool)
    if limit_raw is not None and q["used"] >= limit_raw:
        per = (
            f"${COST_REDDIT_OVERQUOTA_PER_LEAD:.2f}/lead"
            if tool == "vibe_reddit"
            else f"${COST_AUX_CALL:.2f}/call"
        )
        return (
            False,
            f"quota_exceeded: {tool} {q['used']}/{q['limit']} used, "
            f"reset in {q['reset_in_days']} days, "
            f"upgrade or pay {per}",
            q,
        )
    return True, "", q


def _log_usage(api_key: str, tool: str, cost_usd: float, leads_used: int = 0) -> None:
    """记录一次调用 (只写 usage_log, 不扣钱包)。

    配额计数与成本核算统一以 usage_log 为唯一来源 (P0-1 修复后每个调用恰一行):
      - cost_usd = 本次实际从钱包扣减的金额 (超量按次/按线索计费; 配额内一律 0.0)
      - knowledge: cost_usd=0.0 或 COST_AUX_CALL, leads_used=0
      - reddit 配额内: cost_usd=0.0, leads_used=本次返回的线索数 (帖子数 + 评论数)
        —— 线索配额计量 (历史版本曾记 0.002 成本核算, 会造成 SUM(cost_usd) 与实扣不符)
    """
    conn = _db_connect()
    conn.execute(
        "INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
        (api_key, tool, cost_usd, int(leads_used), time.strftime("%Y-%m-%dT%H:%M:%S")),
    )
    conn.commit()
    conn.close()


# ── 深挖机制 (v2.2): 已交付帖子记录, 按 api_key 隔离 ──────────
def _norm_url(url: str) -> str:
    """URL → 规范化去重键: 提取 reddit post id (comments/<id>)。

    URL 格式多变 (带/不带 slug、尾部斜杠、双前缀), 直接存完整 URL 会导致
    深挖排除失效 (同帖 URL 不同 → NOT IN 匹配不上)。用 post id 做去重键。
    """
    if not url:
        return ""
    m = re.search(r"/comments/([A-Za-z0-9]+)", url)
    if m:
        return f"reddit:{m.group(1)}"
    return url  # 非 reddit 帖 (外链) 用原 URL


def _get_delivered_urls(api_key: str, limit: int = 2000) -> set[str]:
    """读取某 key 已交付的帖子 URL (用于查询时排除, 深挖新客户)。"""
    conn = _db_connect()
    rows = conn.execute(
        "SELECT url FROM delivered_log WHERE api_key=? ORDER BY id DESC LIMIT ?",
        (api_key, limit),
    ).fetchall()
    conn.close()
    return {r[0] for r in rows}


def _record_delivered(api_key: str, items: list[dict]) -> None:
    """记录本次交付的帖子 (幂等: UNIQUE(api_key, url), 规范化 key)。

    v2.4: items 为 [{url, title, subreddit}, ...] — 冗余 title/subreddit
    (用户资产: posts.db 清理后仍可查看已交付线索)。
    """
    rows = []
    for it in (items or []):
        u = _norm_url(it.get("url", "")) if isinstance(it, dict) else _norm_url(str(it))
        if not u:
            continue
        if isinstance(it, dict):
            rows.append((api_key, u, it.get("title", ""), it.get("subreddit", "")))
        else:
            rows.append((api_key, u, "", ""))
    if not rows:
        return
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    conn = _db_connect()
    conn.executemany(
        "INSERT OR IGNORE INTO delivered_log (api_key, url, title, subreddit, ts) VALUES (?,?,?,?,?)",
        [(k, u, t, s, ts) for k, u, t, s in rows],
    )
    conn.commit()
    conn.close()


def _list_delivered(api_key: str, limit: int = 50, offset: int = 0) -> list[dict]:
    """查询某 key 已交付线索 (vibe_delivered 工具用, 倒序=最近优先)。"""
    conn = _db_connect()
    rows = conn.execute(
        "SELECT url, title, subreddit, ts FROM delivered_log "
        "WHERE api_key=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (api_key, limit, offset),
    ).fetchall()
    conn.close()
    return [
        {"url": r[0], "title": r[1] or "", "subreddit": r[2] or "", "delivered_at": r[3]}
        for r in rows
    ]


# ── 计费 ────────────────────────────────────────────────────


def _charge(api_key: str, tool: str, cost: float) -> tuple[bool, str]:
    """扣费, 返回 (ok, message)。

    只扣钱包, 不写 usage_log。记账统一由调用方在扣费成功后调 _log_usage() 完成
    —— 保证每个超量调用在 usage_log 中恰一行 (含 cost_usd + leads_used), 避免
    SUM(cost_usd) 双写翻倍 (P0-1 修复: _charge 曾内嵌 INSERT usage_log, 与调用方
    _log_usage 各写一行, 导致同一超量调用同秒两条记录)。

    P1-2 修复 (TOCTOU): 余额校验 (SELECT) 与扣减 (UPDATE) 原为两步非原子,
    并发同 key 调用可同时通过校验 → 负余额。现合并为单条原子条件更新
      UPDATE api_keys SET credit_usd = credit_usd - ? WHERE api_key=? AND credit_usd >= ?
    以 rowcount==0 判定余额不足/key 不存在 —— 并发下只有一个请求能扣成功,
    不可能扣成负数。cost<=0 时不写库直接成功 (0 元无需扣减)。
    """
    if cost <= 0:
        return True, "ok"
    conn = _db_connect()
    try:
        # v2.9 浮点修复: 金额比较用整数分 (ROUND(x*100)), 消除 0.2999999999999998 >= 0.30
        # 误判 (诊断#3: 余额 $0.30 因浮点差被误判 Insufficient credit)。
        # 扣减仍是浮点 (SQLite REAL), 但比较用分单位, 阈值一致不误判。
        cur = conn.execute(
            "UPDATE api_keys SET credit_usd = credit_usd - ? "
            "WHERE api_key=? AND ROUND(credit_usd * 100) >= ROUND(? * 100)",
            (cost, api_key, cost),
        )
        if cur.rowcount == 0:
            # key 不存在或余额不足: 不扣减 (原子条件更新失败), 余额保持不变
            conn.rollback()
            return False, "Insufficient credit — please top up"
        conn.commit()
        return True, "ok"
    finally:
        conn.close()


def _new_api_key() -> str:
    """生成新的 API key: vibedollar_ + 32 位随机 hex"""
    return API_KEY_PREFIX + secrets.token_hex(16)


def _generate_verification_code() -> str:
    """生成 6 位数字验证码 (000000-999999, secrets 保证不可预测)。"""
    return f"{secrets.randbelow(1_000_000):06d}"


# ── 邮箱归一化 (v2.1 安全修复: 防 Gmail 别名绕过查重批量注册) ──
# Gmail 规则: local-part 中 `.` 无意义 (user.name == username), `+tag` 是别名
# (都投递到同一收件箱)。攻击者持 1 个 Gmail 可无限注册, 必须折叠。
# 仅 gmail.com / googlemail.com 适用 —— 其他域名 (如 163.com) 的 `+tag`/点号
# 是真实不同地址, 归一化会误伤, 一律不动。


def _normalize_email(email: str) -> str:
    """邮箱归一化: NFKC + strip + lower + Gmail 别名折叠 (防批量注册绕过查重)。

    先做 Unicode NFKC 归一化 (v2.2 安全修复: 防全角变体绕过查重):
      - 全角字母/数字/符号折叠为半角 (`ｆｕｌｌｗｉｄｔｈ@example.com` -> `fullwidth@example.com`),
        与半角版归一化一致, 全角/半角变体不能各自注册
      - 兼容字符折叠 (如 ① -> 1 等), 统一到同一查重口径
    再 strip + lower + Gmail 别名折叠:
      - 仅对 gmail.com / googlemail.com 做 local-part 归一化:
        - 去掉 local-part 中所有 `.`  (`user.name@gmail.com` -> `username@gmail.com`)
        - 截断 `+tag` 前缀 (`local+tag@domain` -> `local@domain`)
        - googlemail.com 统一为 gmail.com (Google 官方同一收件箱, 防跨域名别名绕过)
    其他域名 (163.com 等) 只做 NFKC+strip+lower, 不做别名折叠。
    (NFKC 也会折叠全角域名, 如 `ｇｍａｉｌ.ｃｏｍ` -> `gmail.com`, 域名比较口径一致)

    幂等: 对已归一化结果再调用结果不变。内部查重/存储统一用该值;
    为简单一致, email_verifications/api_keys 也存归一化值 (若需展示用户
    原始输入可后续加 raw_email 列, 本期不做)。

    Args:
        email: 原始输入邮箱 (可含大小写/首尾空格/全角变体/Gmail 别名)

    Returns:
        str: 归一化邮箱
    """
    # NFKC 先于 strip/lower: 全角空白 (U+3000 等) 也会折叠为半角空格,
    # strip 才能真正去掉首尾全角空格 (v2.2 防全角变体绕过)
    email = unicodedata.normalize("NFKC", email or "").strip().lower()
    if "@" not in email:
        return email
    local, _, domain = email.rpartition("@")
    # FQDN 绝对域名尾点 (gmail.com. == gmail.com, 同一 FQDN): 先 rstrip 再比对,
    # 防 user.name@gmail.com. 绕过白名单 (QA Round 1 实测缺口)
    domain = domain.rstrip(".")
    if domain not in GMAIL_DOMAINS:
        return f"{local}@{domain}"
    # Gmail: 去 local-part 全部 `.`, 截断 `+tag`
    local = local.replace(".", "").split("+", 1)[0]
    return f"{local}@gmail.com"


def _ts_now() -> str:
    """当前时间戳 (与 created_at/locked_until 统一格式 %Y-%m-%dT%H:%M:%S)。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _ts_to_epoch(ts: str) -> float:
    """时间戳字符串转 epoch 秒; 无法解析时返回 +inf。

    返回 +inf 表示"仍在锁定" (fail-closed): locked_until 只会由本服务写入
    合法格式, 若出现脏数据按已锁定处理, 防绕过。
    """
    try:
        return time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return float("inf")


# ── 验证尝试限速 (v2.1 可选增强: 防验证码暴力破解) ──────────
# 内存滑动窗口计数 (单进程够用, FastMCP 默认单 worker); 多实例部署
# 需换 Redis 共享计数 (注释见 _verify_rate_allowed)。
_VERIFY_RATE_LIMIT: dict[str, list[float]] = {}

# ── 验证码发送限速 (v1.4 增强: 防验证码/邮件轰炸) ─────────────
# 网页自助流程 (account.html) 上线后 vibe_register 暴露面变大:
#   - per-email 冷却: 同一邮箱 60s 内只发一次 (防对单邮箱轰炸/骚扰)
#   - 全局发送速率: 60s 窗口内最多 10 封 (防批量换邮箱轰炸; 邮件服务
#     SMTP 授权码本身有每日限额, 此为第一道闸, 避免触发邮商风控)
# 单进程内存计数够用; 多实例部署需换 Redis (与 _verify_rate_allowed 同理)。
_SEND_COOLDOWN: dict[str, float] = {}   # email -> 上次发送时间戳
_SEND_RATE_LIMIT: list[float] = []      # 全局发送时间戳滑动窗口

SEND_COOLDOWN_SECONDS = 60          # 同一 email 两次发送最小间隔
SEND_RATE_MAX_PER_WINDOW = 10       # 全局窗口内最大发送数
SEND_RATE_WINDOW_SECONDS = 60       # 全局窗口时长


def _send_rate_allowed(email: str) -> bool:
    """验证码发送限速: per-email 冷却 + 全局速率。返回 True 放行并记账。

    per-email 超冷却 → False (调用方返回 "please wait before requesting another code")
    全局窗口超限 → False (调用方返回 "too many requests, try again later")
    """
    now = time.time()

    # ① per-email 冷却: 同一邮箱 60s 内只允许发一次
    last = _SEND_COOLDOWN.get(email, 0.0)
    if now - last < SEND_COOLDOWN_SECONDS:
        return False

    # ② 全局速率: 60s 窗口内至多 SEND_RATE_MAX_PER_WINDOW 封
    while _SEND_RATE_LIMIT and _SEND_RATE_LIMIT[0] <= now - SEND_RATE_WINDOW_SECONDS:
        _SEND_RATE_LIMIT.pop(0)
    if len(_SEND_RATE_LIMIT) >= SEND_RATE_MAX_PER_WINDOW:
        return False

    # 放行: 记录发送时间戳 (email 冷却 + 全局计数)
    _SEND_COOLDOWN[email] = now
    _SEND_RATE_LIMIT.append(now)

    # 兜底防内存膨胀
    if len(_SEND_COOLDOWN) > 10_000:
        cutoff = now - SEND_COOLDOWN_SECONDS
        for k in [k for k, v in _SEND_COOLDOWN.items() if v <= cutoff]:
            _SEND_COOLDOWN.pop(k, None)
    if len(_SEND_RATE_LIMIT) > SEND_RATE_MAX_PER_WINDOW * 100:
        _SEND_RATE_LIMIT[:] = _SEND_RATE_LIMIT[-SEND_RATE_MAX_PER_WINDOW:]
    return True


def _verify_rate_allowed(email: str) -> bool:
    """按 email 的验证尝试限速: 窗口内最多 VERIFY_RATE_LIMIT_MAX 次。

    返回 True 表示本次尝试放行 (并记账); False 表示超限 (调用方返回
    "too many attempts, try again later")。

    仅统计 vibe_verify 尝试, 不含 vibe_register (register 只发验证码、
    不发 key 不送钱, 无爆破价值)。与 DB 锁定 (fail_count>=5) 构成纵深防御:
    锁定管"连续失败", 限速管"慢速/分布式节奏"。

    单进程内存计数够用; 多实例部署需换成 Redis 共享计数 (计数跨进程
    共享, 否则每实例各 10 次/窗口)。
    """
    now = time.time()
    window = _VERIFY_RATE_LIMIT.setdefault(email, [])
    # 剪掉窗口外时间戳 (列表至多 VERIFY_RATE_LIMIT_MAX 条, pop(0) 开销可忽略)
    while window and window[0] <= now - VERIFY_RATE_LIMIT_WINDOW_SECONDS:
        window.pop(0)
    if len(window) >= VERIFY_RATE_LIMIT_MAX:
        return False
    window.append(now)
    # 兜底防内存膨胀: 条目过多时清理窗口外键 (仅偶尔触发)
    if len(_VERIFY_RATE_LIMIT) > 10_000:
        cutoff = now - VERIFY_RATE_LIMIT_WINDOW_SECONDS
        for k in [k for k, v in _VERIFY_RATE_LIMIT.items() if not v or v[-1] <= cutoff]:
            _VERIFY_RATE_LIMIT.pop(k, None)
    return True


def _is_email_registered(email: str) -> bool:
    """email 是否已完成注册: api_keys 已有记录, 或验证记录已验证 (verified=1)。

    注册查重 + 验证防重放共用: 同一 email 只能注册一次。
    入参先归一化 (Gmail 别名折叠), 与入库口径一致。
    """
    email = _normalize_email(email)
    conn = _db_connect()
    try:
        row = conn.execute("SELECT 1 FROM api_keys WHERE email=? LIMIT 1", (email,)).fetchone()
        if row:
            return True
        row = conn.execute(
            "SELECT 1 FROM email_verifications WHERE email=? AND verified=1 LIMIT 1", (email,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


# ── 聚合视图 (Free 档: 不导出全量明细) ──────────────────────


def _aggregate_knowledge(data: dict, limit: int = 3) -> dict:
    """把知识库查询结果压成聚合视图: 收入中位数 + 渠道 Top + 工具链 Top + TOP3 摘要。

    仅用于 Free 档: 不导出案例全量明细字段 (description/founder/build/business 等
    均不下发), 只给统计值与 TOP3 案例摘要 (name/revenue_mrr/tagline)。
    """
    cases = data.get("similar_cases", [])
    revenues = sorted(c.get("revenue_mrr", 0) or 0 for c in cases)
    n = len(revenues)
    median = 0.0
    if n:
        mid = n // 2
        median = revenues[mid] if n % 2 else (revenues[mid - 1] + revenues[mid]) / 2
    top_cases = [
        {
            "name": c.get("name", ""),
            "revenue_mrr": c.get("revenue_mrr", 0),
            "tagline": c.get("tagline", ""),
        }
        for c in cases[:max(1, int(limit))]
    ]
    return {
        "view": "aggregate",
        "matched_count": n,
        "median_revenue_mrr": round(median, 2),
        "top_channels": data.get("available_channels", [])[:5],
        "top_tools": data.get("available_tools", [])[:5],
        "top_cases": top_cases,
    }


# ── 工具: 账户 ──────────────────────────────────────────────


@mcp.tool()
def vibe_register(email: str) -> dict:
    """注册: 发送 6 位邮箱验证码 (无鉴权)。验证通过后由 vibe_verify 发放 API key。

    v2.0 安全修复 (防批量注册滥用): 不再直接发 key, 改为两步注册:
      1. vibe_register(email)  → 校验邮箱 + 查重 + 发送验证码, 返回 pending
      2. vibe_verify(email, code) → 验证通过才建 api_keys
    已注册邮箱 (api_keys 有记录或已验证) 直接拒绝, 防重复注册。
    同 email 未验证前重复调用 → 重新生成验证码重发 (幂等 pending)。

    Args:
        email: 注册邮箱

    Returns:
        {"ok": bool, "status": str, "message": str, "email": str, "error": str}
        status=pending 表示验证码已发送, 等待 vibe_verify 验证 (不发 key)。
    """
    # 归一化: strip + lower + Gmail 别名折叠 (user.name+tag@gmail.com -> username@gmail.com)。
    # 内部查重/存储/返回统一用归一化值 (简单一致; 若需展示原始输入可后续加 raw_email 列)。
    email = _normalize_email(email)
    if not EMAIL_RE.match(email):
        return {"ok": False, "status": "", "message": "", "email": email, "error": "Invalid email"}
    _init_db()
    # v2.4 找回模式: 已注册邮箱不再拒绝, 而是也发验证码 (用户可凭码找回已有 key)。
    # 与未注册一致走同一验证码流程; 区分: vibe_verify 对已注册返回已有 key (不新建)。
    # 保留: 不重复发 key 邮件 (注册时已发), 不发新账号。
    if _is_email_registered(email):
        registered = True
    else:
        registered = False

    # v1.4 发送限速: per-email 冷却 (60s) + 全局速率 (60s 内 ≤10 封)
    # 防验证码轰炸/骚扰 (网页自助流程上线后暴露面变大; 邮件服务 SMTP 有每日限额, 此为第一道闸)
    if not _send_rate_allowed(email):
        return {
            "ok": False,
            "status": "",
            "message": "",
            "email": email,
            "error": "rate limited, please wait 60 seconds before requesting another code",
        }

    # 生成验证码并入库 (覆盖旧记录; 未验证前重复注册 = 重新生成重发)
    # 重新生成时重置 fail_count/locked_until: 用户已拿到新码, 之前失败的锁定不再适用
    code = _generate_verification_code()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    conn = _db_connect()
    try:
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified, fail_count, locked_until) "
            "VALUES (?,?,?,0,0,NULL) "
            "ON CONFLICT(email) DO UPDATE SET code=excluded.code, created_at=excluded.created_at, "
            "verified=0, fail_count=0, locked_until=NULL",
            (email, code, now),
        )
        conn.commit()
    finally:
        conn.close()

    sent = send_verification_code(email, code)
    if not sent:
        # 邮件服务未配置/发送失败: 功能降级不崩; 验证码已入库, 部署方配好 SMTP 后重试即可
        return {"ok": True, "status": "pending", "message": "验证码已发送到邮箱（邮件服务未配置，请联系管理员）", "email": email, "error": ""}
    # v2.4: 已注册用户提示"找回 key" (非新注册)
    msg = "验证码已发送到邮箱（已注册账号，验证后将返回你的 API key）" if registered else "验证码已发送到邮箱"
    return {"ok": True, "status": "pending", "message": msg, "email": email, "error": ""}


@mcp.tool()
def vibe_verify(email: str, code: str) -> dict:
    """用邮箱验证码完成注册: 发放 API key (Free 档)。无鉴权。注册不送钱 (v1.3 起)。

    校验: 验证记录存在 + code 匹配 + 10 分钟内 + 未使用 (verified=0)。
    通过后标记 verified=1 (防重放), 同一 email 只能注册一次。
    失败返回统一错误 "invalid or expired code" (不泄露记录是否存在);
    锁定/限速超限返回 "too many attempts, try again later"。

    v2.1 安全修复 (防验证码暴力破解): 校验前先做
      - 限速: 60 秒内最多 10 次尝试 (内存滑动窗口, 单进程够用; 多实例需换 Redis)
      - 锁定: 连续 5 次错误码 → 锁定 15 分钟; 锁定期内一律拒绝 (不校验 code)
      - 正确码 → 重置失败计数; 锁定期过后可重试 (计数归零重新给足 5 次)

    Args:
        email: 注册邮箱 (与 vibe_register 一致)
        code: 6 位验证码 (10 分钟内有效)

    Returns:
        {"ok": bool, "api_key": str, "credit_usd": float, "tier": str,
         "email": str, "error": str}
    """
    # 归一化 (与 vibe_register 同口径): strip + lower + Gmail 别名折叠。
    # 内部查重/存储/返回统一用归一化值 (简单一致; 若需展示原始输入可后续加 raw_email 列)。
    email = _normalize_email(email)
    code = (code or "").strip()
    if not EMAIL_RE.match(email) or not code:
        return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "invalid or expired code"}
    _init_db()
    # v2.4: 已注册邮箱不再拒绝 —— 走找回模式: 验证码正确时返回已有 key (不新建)。
    # 未注册: 验证码正确时新建账号发 key (原逻辑)。
    is_registered = _is_email_registered(email)

    # 限速 (v2.1): 按 email 滑动窗口计数, 超限拒绝 (在 DB 锁定之前, 兜底慢速爆破)
    if not _verify_rate_allowed(email):
        return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "too many attempts, try again later"}

    conn = _db_connect()
    try:
        row = conn.execute(
            "SELECT code, created_at, verified, COALESCE(fail_count,0), locked_until "
            "FROM email_verifications WHERE email=?",
            (email,),
        ).fetchone()
        if not row or row[2] != 0:
            return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "invalid or expired code"}
        stored_code, created_at, _verified, fail_count, locked_until = row

        # 锁定检查 (v2.1): 锁定期内一律拒绝, 不校验 code (防爆破)
        if locked_until:
            if time.time() < _ts_to_epoch(locked_until):
                return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "too many attempts, try again later"}
            # 锁定期已过: 清除锁定并把计数归零, 重新给足尝试次数
            conn.execute(
                "UPDATE email_verifications SET locked_until=NULL, fail_count=0 WHERE email=?",
                (email,),
            )
            conn.commit()
            fail_count = 0

        if stored_code != code:
            # 错误码: 计数 +1, 达阈值锁定
            fail_count += 1
            if fail_count >= VERIFY_MAX_FAILURES:
                conn.execute(
                    "UPDATE email_verifications SET fail_count=0, locked_until=? WHERE email=?",
                    (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + VERIFY_LOCKOUT_SECONDS)), email),
                )
                conn.commit()
                return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "too many attempts, try again later"}
            conn.execute("UPDATE email_verifications SET fail_count=? WHERE email=?", (fail_count, email))
            conn.commit()
            return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "invalid or expired code"}
        try:
            created_ts = time.mktime(time.strptime(created_at, "%Y-%m-%dT%H:%M:%S"))
        except (TypeError, ValueError):
            return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "invalid or expired code"}
        if time.time() - created_ts > VERIFICATION_TTL_SECONDS:
            return {"ok": False, "api_key": "", "credit_usd": 0.0, "tier": "free", "email": email, "error": "invalid or expired code"}

        # 验证通过: 重置失败计数/锁定, 标记已验证 (防重放)
        if is_registered:
            # v2.4 找回模式: 已注册 → 返回已有 key (不新建, 不重复发 key 邮件)
            row = conn.execute(
                "SELECT api_key, credit_usd, tier FROM api_keys WHERE email=?",
                (email,),
            ).fetchone()
            conn.execute(
                "UPDATE email_verifications SET verified=1, fail_count=0, locked_until=NULL WHERE email=?",
                (email,),
            )
            conn.commit()
            conn.close()
            if row:
                return {
                    "ok": True,
                    "api_key": row[0],
                    "credit_usd": round(row[1] or 0, 6),
                    "tier": row[2] or "free",
                    "email": email,
                    "error": "",
                }
            # 理论不可达 (注册即有记录): 兜底走新建
        api_key = _new_api_key()
        conn.execute(
            "INSERT INTO api_keys (api_key, email, credit_usd, created_at, status, tier) VALUES (?,?,?,?,?,?)",
            (api_key, email, FREE_CREDIT_USD, time.strftime("%Y-%m-%dT%H:%M:%S"), "active", "free"),
        )
        conn.execute(
            "UPDATE email_verifications SET verified=1, fail_count=0, locked_until=NULL WHERE email=?",
            (email,),
        )
        conn.commit()
    finally:
        conn.close()

    # API Key 通知邮件 (方案 A): 用户自助注册+支付后, key 只在页面一次性展示,
    # sessionStorage 关标签即清且无找回机制 —— 这里把 key 发到注册邮箱防丢失。
    # 只在验证成功时发一次 (vibe_verify 幂等: 已注册 email 提前返回, 不会重复发)。
    # 发送失败不阻断: key 已落库, 用户仍可通过 vibedollar.net/account.html 查看。
    try:
        sent = send_api_key_email(email, api_key)
    except Exception as e:  # noqa: BLE001 — 邮件异常兜底, 绝不影响验证成功结果
        logger.warning("API key 通知邮件发送异常 email=%s: %s", email, e)
        sent = False
    if not sent:
        logger.warning("API key 通知邮件发送失败 email=%s (不影响验证结果, key 已创建)", email)

    return {
        "ok": True,
        "api_key": api_key,
        "credit_usd": FREE_CREDIT_USD,
        "tier": "free",
        "email": email,
        "error": "",
    }


@mcp.tool()
def vibe_balance(headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """查询 API key 余额 / tier / 当月各工具配额余量。鉴权走 HTTP 请求头 `Authorization: Bearer <api_key>`。

    Args:
        (无业务参数; api_key 由请求头注入)

    Returns:
        {"ok": bool, "api_key": str, "credit_usd": float, "tier": str, "status": str,
         "quota": {"vibe_knowledge": {used, limit, reset_in_days}, ...}, "error": str}
    """
    ok, msg, credit = _auth_from_headers(headers)
    api_key = _extract_key(headers)
    if not ok:
        return {"ok": False, "api_key": api_key, "credit_usd": 0.0, "tier": "free", "status": "unknown", "error": msg}
    tier = _get_tier(api_key)
    quota = {tool: _quota_info(api_key, tool) for tool in QUOTA_TOOLS}
    # v2.4: 前端判断 Welcome Credit 是否已领取 (每人一次) → 已领取则 UI 置灰
    welcome_credit_used = False
    try:
        conn = _db_connect()
        n = conn.execute(
            "SELECT COUNT(*) FROM credit_logs WHERE api_key=? AND credit_type='welcome_credit'",
            (api_key,),
        ).fetchone()[0]
        conn.close()
        welcome_credit_used = n > 0
    except Exception:  # noqa: BLE001
        welcome_credit_used = False
    return {
        "ok": True,
        "api_key": api_key,
        "credit_usd": round(credit, 6),
        "tier": tier,
        "status": "active",
        "welcome_credit_used": welcome_credit_used,
        "quota": quota,
        "error": "",
    }


# ── 工具: 数据端点 (全部零 LLM 依赖) ────────────────────────


@mcp.tool()
def vibe_knowledge(
    product_type: str = "",
    min_revenue: int = 0,
    limit: int = 5,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """查询 vibedollar 知识库: 类似案例 / 可用渠道 / 工具链 / 新发现候选。
    鉴权走 HTTP 请求头 `Authorization: Bearer <api_key>`。

    Free 档返回聚合视图 (收入中位数/渠道 Top/工具链 Top/TOP3 案例摘要, 不导出全量明细);
    Starter/Pro 返回全量明细 (limit 上限 20/50)。

    Args:
        product_type: 产品类型关键词 (如 saas / marketplace / utility, 为空返回全部)
        min_revenue: 最低月收入过滤 ($/mo, 默认 0 不过滤; 应用于知识库命中与候选池)
        limit: 最大返回案例数 (Free 档固定 TOP3 摘要)
        (api_key 由请求头注入, 不在此参数中)

    Returns:
        {"ok": bool, "data": {
            "view": "full|aggregate", "matched_count": int,
            "median_revenue_mrr": float, "top_channels": [...], "top_tools": [...],
            "top_cases": [...], "similar_cases": [...], "search_results": [...],
            "candidates": [...], "searched": bool
         }, "cost_usd": 0.0|0.05, "remaining_credit": float,
         "quota": {used, limit, reset_in_days}, "error": str}
        similar_cases: 知识库命中案例 (source="knowledge")
        search_results: 知识库弱命中时的网络搜索补充 (source="search", 有则 searched=true)
        candidates: 候选池未入库案例 (source="candidate", 新发现候选)
    """
    ok, msg, credit = _auth_from_headers(headers)
    api_key = _extract_key(headers)
    if not ok:
        return {"ok": False, "error": msg, "data": {}, "cost_usd": COST_KNOWLEDGE, "remaining_credit": 0.0}

    # 配额校验 (当月 COUNT)
    q_ok, q_msg, quota = _enforce_quota(api_key, "vibe_knowledge")
    overquota = not q_ok
    effective_cost = COST_AUX_CALL if overquota else 0.0

    tier = _get_tier(api_key)
    # v1.6: 付费用户 (充值余额>0 或订阅) → full 全量明细; 未付费 → aggregate 摘要
    # (纯付费语义: 无免费档, 未付费用户无额度本就走不到查询, 付费用户一律全量)
    view = TIERS.get(tier, {}).get("knowledge_view", "aggregate")
    if not _is_paid_user(api_key):
        view = "aggregate"
    else:
        view = "full"
    if view == "aggregate":
        # 聚合视图: 拉全量匹配集 (知识库 483, 500 足够) 计算中位数/分布
        fetch_limit = 500
    else:
        max_limit = TIERS.get(tier, {}).get("knowledge_max_limit", 20)
        fetch_limit = min(max(1, int(limit)), max_limit)

    from pipeline.modules import query_knowledge, discover_cases

    product_type = (product_type or "").strip()
    min_revenue = max(0, int(min_revenue or 0))

    # P1-1 修复: 先执行查询 (收集结果), 成功后才扣费 —— 查询失败不扣钱。
    # 原实现先 _charge($0.05) 再查询, 查询失败已扣费无退款 (charge without service);
    # 现改为失败返回 cost_usd=0 且余额不变, 与 vibe_reddit「先搜后扣」口径一致。
    try:
        data = query_knowledge(product_type=product_type, limit=fetch_limit, min_revenue=min_revenue)
    except Exception as e:  # noqa: BLE001 — 工具边界统一容错
        return {"ok": False, "error": f"knowledge query failed: {e}", "data": {}, "cost_usd": COST_KNOWLEDGE, "remaining_credit": credit, "quota": quota}

    # 知识库优先 + 搜索补充 (v2.3): 匹配数 < 3 视为弱命中 → 用产品关键词做全网搜索
    # 补充案例。搜索受控 (单次最多 1 次 AnySearch, 防配额耗尽) 且失败不阻塞
    # (只返回知识库结果)。
    matched_count = int(data.get("matched_count") or len(data.get("similar_cases") or []))
    searched = False
    search_results: list[dict] = []
    if product_type and matched_count < KNOWLEDGE_WEAK_MATCH_THRESHOLD:
        searched, search_results = _knowledge_search_fallback(product_type)

    # 候选池未入库案例 (新发现候选, source="candidate"): discover_cases 内联进
    # knowledge 查询 —— 按 min_revenue 过滤 starter_story_businesses.json,
    # 返回未收录到知识库的候选。失败不阻塞 (只返回知识库 + 搜索结果)。
    candidates: list[dict] = []
    try:
        discovered = discover_cases(min_revenue=min_revenue, max_results=KNOWLEDGE_CANDIDATE_MAX)
        candidates = [
            c if c.get("source") == "candidate" else dict(c, source="candidate")
            for c in (discovered or [])
        ]
    except Exception as e:  # noqa: BLE001 — 候选池异常不影响知识库主结果
        logger.warning("candidate pool discovery failed (non-blocking): %s", e)

    if overquota:
        # v1.5: 超 aux 配额按 $0.05/次从钱包扣 (辅助工具按次计费, 非线索)
        ch_ok, ch_msg = _charge(api_key, "vibe_knowledge", COST_AUX_CALL)
        if not ch_ok:
            return {"ok": False, "error": ch_msg, "data": {}, "cost_usd": COST_KNOWLEDGE, "remaining_credit": credit, "quota": quota}
        remaining = credit - COST_AUX_CALL
    else:
        remaining = credit

    if view == "aggregate":
        out_data = _aggregate_knowledge(data, limit=3)
        # 聚合视图不导出全量明细: similar_cases 置空, 搜索/候选只给 TOP3 摘要
        out_data["similar_cases"] = []
        out_data["search_results"] = _summarize_search_results(search_results, limit=3)
        out_data["candidates"] = _summarize_candidates(candidates, limit=3)
        out_data["searched"] = searched
    else:
        # full view: 聚合统计 + 全量明细并存 (付费用户两者都要)
        # v1.6 修复: 仅返回 similar_cases 会丢 median/top_channels/top_tools
        # (知识库核心统计值), 付费用户应有完整视图
        agg = _aggregate_knowledge(data, limit=3)
        out_data = dict(data)
        out_data["view"] = "full"
        out_data["matched_count"] = agg.get("matched_count")
        out_data["median_revenue_mrr"] = agg.get("median_revenue_mrr")
        out_data["top_channels"] = agg.get("top_channels")
        out_data["top_tools"] = agg.get("top_tools")
        out_data["top_cases"] = agg.get("top_cases")
        out_data["similar_cases"] = [
            dict(c, source="knowledge") for c in (data.get("similar_cases") or [])
        ]
        out_data["search_results"] = search_results
        out_data["candidates"] = candidates
        out_data["searched"] = searched

    _log_usage(api_key, "vibe_knowledge", effective_cost)
    quota = _quota_info(api_key, "vibe_knowledge")  # 响应显示本次调用后的余量
    return {
        "ok": True,
        "data": out_data,
        "cost_usd": effective_cost,
        "remaining_credit": round(remaining, 6),
        "quota": quota,
        "error": "",
    }


# ── 知识库搜索补充 (v2.3) ───────────────────────────────────
# 知识库弱命中 (< KNOWLEDGE_WEAK_MATCH_THRESHOLD) 时用产品关键词做全网搜索,
# 结果作为"搜索补充案例"并入返回 (source="search")。
# 受控: 单次调用最多 1 次 AnySearch (防配额耗尽); 失败不阻塞 (try/except → 空结果)。


def _parse_web_search_results(text: str) -> list[dict]:
    """解析全网搜索结果文本 (AnySearch general 格式: `### N. title` + URL + 正文)。

    parse_search_results 仅保留 reddit 元数据条目 (Subreddit/Author/Score),
    全网搜索 (reddit_only=False) 返回的是 general 结果, 需宽松解析。

    Args:
        text: anysearch(reddit_only=False) 返回的原始文本

    Returns:
        [{title, url, subreddit, score, snippet}] (按 URL 去重, 最多返回全部有效条)
    """
    if not text:
        return []
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    results: list[dict] = []
    seen: set[str] = set()
    for block in re.split(r"\n(?=### \d+\.)", text):
        block = block.strip()
        header_match = re.match(r"### \d+\.\s*(.*)", block)
        if not header_match:
            continue
        title = header_match.group(1).strip()
        if not title:
            continue
        url_match = re.search(r"-\s*\*\*URL\*\*:\s*(\S+)", block)
        if not url_match:
            continue
        url = url_match.group(1).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        # 正文: 第一个非空且非 URL/元数据标记的行 (AnySearch general 返回结构)
        snippet = ""
        for line in block.splitlines():
            line = line.strip()
            if not line or line.startswith("###") or line.startswith("- **URL**"):
                continue
            if re.match(r"^(Title|Author|Score|Comments|Subreddit|Published|Source|Date):", line):
                continue
            snippet = line
            break
        results.append({
            "title": title,
            "url": url,
            "subreddit": "",
            "score": 0,
            "snippet": snippet,  # v2.7: 完全不截断
        })
    return results


def _knowledge_search_fallback(product_type: str) -> tuple[bool, list[dict]]:
    """知识库弱命中时的全网搜索补充 (受控: 单次调用最多 1 次 AnySearch)。

    Args:
        product_type: 产品类型关键词 (已 strip, 非空)

    Returns:
        (searched, results):
        - searched: 是否实际执行了搜索 (True=执行且成功)
        - results: 搜索补充案例列表 (每条 {title, url, subreddit, score, snippet, source})
    """
    try:
        import os

        from pipeline.config import Config
        from pipeline.search import anysearch

        work_dir = Path(__file__).parent
        key = os.getenv("DEEPSEEK_API_KEY", "")
        config = Config(deepseek_key=key, prompt_dir=work_dir / "prompts")
        config.search_results = KNOWLEDGE_SEARCH_MAX_RESULTS
        raw = anysearch(product_type, config, reddit_only=False) or ""
        parsed = _parse_web_search_results(raw)
        results = [
            dict(p, source="search") for p in parsed[:KNOWLEDGE_SEARCH_MAX_RESULTS]
        ]
        return (True, results)
    except Exception as e:  # noqa: BLE001 — 搜索兜底失败不阻塞主查询
        logger.warning("knowledge search fallback failed (non-blocking): %s", e)
        return (False, [])


def _summarize_search_results(results: list[dict], limit: int = 3) -> list[dict]:
    """聚合视图用: 搜索补充只给摘要字段 (title/url/snippet), 不导出全量。"""
    return [
        {
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "snippet": r.get("snippet", ""),
            "source": "search",
        }
        for r in (results or [])[:max(1, int(limit))]
    ]


def _summarize_candidates(candidates: list[dict], limit: int = 3) -> list[dict]:
    """聚合视图用: 候选池未入库只给摘要字段 (name/revenue_mrr/tagline)。"""
    return [
        {
            "name": c.get("name", ""),
            "revenue_mrr": c.get("revenue_mrr", 0),
            "tagline": c.get("tagline", ""),
            "source": "candidate",
        }
        for c in (candidates or [])[:max(1, int(limit))]
    ]


# ── 评论相关性标注 (零 LLM, 纯规则) ──────────────────────────
# 产品核心价值: "把产品翻译成需求信号" —— 每条评论都要回答
# "为什么这条评论的人像你的潜在客户"。词表与匹配在 pipeline/signal_lexicon.py,
# 这里只负责评分 (命中类别权重 + 评论长度) 与生成人话 reason。
NO_SIGNAL_REASON = "提及相关话题，但未表达明确需求信号（未命中 6 类意图信号），潜在性弱"
NO_SIGNAL_MAX_SCORE = 15  # 无信号命中时 score 一律 <20


# ── 帖子级意图评估 (v1.1, 完全独立于评论 relevance) ──────────────
# 评论 relevance 回答"这条评论的人像不像买家" (内容信号);
# 帖子 intent 回答"这个帖子本身是不是需求帖" (上下文信号)。
# 两者独立打分, 互不影响: 弱帖不降评论分, 强评论不抬弱帖分。
_INTENT_WEIGHTS = {
    "solution_request": 40,  # 最直接买家信号: "looking for a tool that..."
    "pain_point": 30,        # 痛点持有者: "so frustrated with..."
    "alternatives": 25,      # 竞品迁移者: "switching from notion"
    "money": 20,             # 付费意愿: "would pay for"
    "optimization": 15,      # 优化需求: "wish it was faster"
    "advice_request": 15,    # 求建议: "any advice on..."
}
_INTENT_STRONG = 40   # intent_score >= 40 → strong
_INTENT_MEDIUM = 20   # intent_score >= 20 → medium


def _score_post_intent(title: str, body: str) -> dict:
    """对帖子 title+body 做需求意图评估 (纯规则, 零 LLM)。

    复用 signal_lexicon.match_signals (评论级同一套信号词库), 权重不同:
      solution_request 40 / pain_point 30 / alternatives 25 / money 20 /
      optimization 15 / advice_request 15; 无信号命中封顶 15。

    Returns:
        {"level": "strong"|"medium"|"weak", "score": int(0-100),
         "tags": [类别id...], "reason": str}
    """
    from pipeline.signal_lexicon import match_signals
    text = f"{title or ''} {body or ''}".strip()
    hits = match_signals(text)
    tags = list(dict.fromkeys(h.category for h in hits))  # 去重保序
    score = 0
    for tag in tags:
        score += _INTENT_WEIGHTS.get(tag, 0)
    if not tags:
        score = min(score, NO_SIGNAL_MAX_SCORE)  # 无信号封顶 15 (<20 weak)
    score = min(100, max(0, score))
    if score >= _INTENT_STRONG:
        level = "strong"
    elif score >= _INTENT_MEDIUM:
        level = "medium"
    else:
        level = "weak"
    if hits:
        parts = [f"提到「{h.phrase}」（{h.reason_cn}）" for h in hits[:2]]
        reason = "；".join(parts)
    else:
        reason = NO_SIGNAL_REASON
    return {"level": level, "score": score, "tags": tags, "reason": reason}


def _comment_relevance_score(tags: list[str], text: str) -> int:
    """计算评论相关性分数 (0-100, 纯规则)。

    规则:
      1. 每个命中类别按权重累加 (pain_point/solution_request 35,
         alternatives 30, money/optimization 25, advice_request 20)
      2. 评论长度加成: 每 100 字符 +1, 最多 +10 (越长越可能是认真表达)
      3. 无任何信号命中时封顶 NO_SIGNAL_MAX_SCORE=15 (<20)
      4. 总分封顶 100

    Args:
        tags: 命中的需求信号类别 id 列表 (可为空)
        text: 原始评论文本 (用于长度加成)

    Returns:
        int 分数 (0-100)
    """
    from pipeline.signal_lexicon import category_lookup

    weight = 0
    for tag in tags:
        cat = category_lookup(tag)
        if cat:
            weight += int(cat["weight"])
    length_bonus = min(10, len((text or "").strip()) // 100)
    score = weight + length_bonus
    if not tags:
        score = min(score, NO_SIGNAL_MAX_SCORE)
    return min(100, max(0, int(score)))


def _evaluate_comment_relevance(text: str) -> dict:
    """对单条评论做需求信号相关性评估 (纯规则, 零 LLM 铁律)。

    返回:
        {"score": int(0-100), "tags": [类别 id...], "reason": str}
      - tags: 命中的需求信号类别 (如 ["solution_request", "alternatives"])
      - reason: 一句话人话说明"为什么像潜在客户", 基于命中的类别 +
        匹配到的原文短语片段生成; 无信号时用降级说明。
    """
    text = (text or "").strip()
    hits = match_signals(text)
    tags = [h.category for h in hits]
    score = _comment_relevance_score(tags, text)

    if not hits:
        return {"score": score, "tags": [], "reason": NO_SIGNAL_REASON}

    parts = [f"提到「{h.phrase}」（{h.reason_cn}）" for h in hits]
    if score >= 70:
        strength = "强烈"
    elif score >= 45:
        strength = "明显"
    else:
        strength = "初步"
    reason = "；".join(parts) + f" —— {strength}潜在买家信号"
    return {"score": score, "tags": tags, "reason": reason}


# ── 需求论证报告 (纯规则聚合, 零 LLM) ───────────────────────
# 产品核心价值: 论证"确实有 N 个潜在客户真实存在"——把"可能有人需要"升级为
# "确实有 N 个人在 Reddit 上说要这个"。聚合帖子+评论相关性, 纯规则统计,
# 论证逻辑(阈值/统计)在服务端, 用户只看到结论 (保密原则, 类比推荐算法不公开)。
SIGNAL_COMMENT_MIN_SCORE = 20   # relevance.score >= 20 视为命中需求信号
STRONG_SIGNAL_MIN_SCORE = 60    # relevance.score >= 60 视为强信号
STRONG_SIGNAL_COMMENT_MIN = 5   # verdict=strong 所需最少信号评论数
STRONG_STRONG_COMMENT_MIN = 2   # verdict=strong 所需最少强信号评论数
MEDIUM_SIGNAL_COMMENT_MIN = 2   # verdict=medium 所需最少信号评论数


def _truncate_report(text: str, max_len: int) -> str:
    """截断文本到 max_len 字符, 超长补省略号 (需求论证报告展示用)。"""
    text = (text or "").strip()
    if len(text) <= max_len:
        return text
    return text[:max_len] + "…"


def _record_expansion_feedback(product: str, kw_angles: list[dict],
                               posts_out: list) -> None:
    """v3.1 (P2 扩词溯源反馈): 记录本次查询的扩词角度 + 结果相关度。

    数据: expansion_feedback (product, kw, angle, avg_relevant, n_posts, ts)
    用途: 离线聚合 → 低效角度 (多次查询 avg_relevant 低) → 溯源改正向提示词
          (product_why.md), 而非负例 (用户 2026-08-16 定调)。
    - 相关度: LLM 打分 relevance.score (LLM 判定, 主评分)
    - 幂等: 每查询记一条 (kw, angle, product) — 无需去重 (跨查询聚合才有意义)
    - 失败不影响响应
    """
    if not kw_angles or not posts_out:
        return
    try:
        # 本次查询各帖平均相关分 (LLM 打分; 规则兜底时 score 也可用)
        scores = []
        for p in posts_out:
            s = (p.get("intent") or {}).get("score")
            if isinstance(s, (int, float)):
                scores.append(s)
        if not scores:
            return
        avg = sum(scores) / len(scores)
        conn = sqlite3.connect(str(DB_PATH), timeout=5)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        for x in kw_angles:
            conn.execute(
                "INSERT INTO expansion_feedback "
                "(product, kw, angle, avg_relevant, n_posts, ts) VALUES (?,?,?,?,?,?)",
                (product[:100], (x.get("kw") or "")[:100], (x.get("angle") or "")[:100],
                 round(avg, 2), len(scores), ts))
        conn.commit()
        conn.close()
    except Exception as e:  # noqa: BLE001 — 反馈记录失败不影响响应
        logger.warning("expansion_feedback 记录失败: %s", e)


def _save_recall_trace(product, search_kw_list, used_keywords, db_hits_before_exclude,
                       source_status, posts_out, api_key) -> None:
    """v3.3 (召回诊断): 完整保存一次查询的扩展词 + 结果链路。

    数据: recall_trace (product, m3_kws, used_kws, db_hits_before_exclude,
          source_status, returned_posts, returned_count, delivered_count, ts)
    用途: 分析召回瓶颈 — 扩展词多少 / 查库命中多少 / 搜索源返回多少 /
          排除多少 / 最终返回多少, 定位"只搜到 1 条"的环节。
    失败不影响响应 (纯诊断记录)。
    """
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=5)
        conn.execute(
            "INSERT INTO recall_trace "
            "(product, m3_kws, used_kws, db_hits_before_exclude, source_status, "
            "returned_posts, returned_count, delivered_count, ts) VALUES (?,?,?,?,?,?,?,?,?)",
            ((product or "")[:200],
             json.dumps([str(k) for k in (search_kw_list or [])], ensure_ascii=False)[:2000],
             json.dumps([str(k) for k in (used_keywords or [])], ensure_ascii=False)[:2000],
             int(db_hits_before_exclude or 0),
             str(source_status or "")[:40],
             json.dumps([{"title": p.get("title", "")[:100], "url": p.get("url", ""),
                          "subreddit": p.get("subreddit", "")}
                         for p in (posts_out or [])], ensure_ascii=False)[:4000],
             len(posts_out or []),
             len(_get_delivered_urls(api_key)),
             time.strftime("%Y-%m-%dT%H:%M:%S")))
        conn.commit()
        conn.close()
    except Exception as e:  # noqa: BLE001 — 诊断记录失败不影响响应
        logger.warning("recall_trace 保存失败: %s", e)


def _collect_eval_pool(product: str, search_kw: str, posts_out: list) -> None:
    """v2.8 (LLM 蒸馏数据管道): 线上真实查询的帖子+评论全量入库 eval_pool。

    供 LLM 补判 (ground truth) → 持续扩充训练集 (解决固定测试集过拟合)。
    - 幂等: url+text 去重 (同一查询多次返回同一帖不重复存)
    - 异步友好: 不抛异常, 失败仅警告 (不影响响应)
    - 隐私: 只存公开 Reddit 文本 + 用户 product 词, 不关联 api_key
    """
    if not posts_out:
        return
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=5)
        cur = conn.cursor()
        # 已存在的 (url, text) 集合 — 去重
        urls = [p.get("url", "") for p in posts_out if p.get("url")]
        seen = set()
        if urls:
            ph = ",".join("?" for _ in urls)
            seen = {r[0] for r in cur.execute(
                f"SELECT url FROM eval_pool WHERE url IN ({ph})", urls).fetchall()}
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        n = 0
        for p in posts_out:
            url = p.get("url", "")
            if not url or url in seen:
                continue
            seen.add(url)
            # 帖子 — v3.0.1: 不截断 (完整存储, LLM 补判不丢信号)
            cur.execute(
                "INSERT INTO eval_pool (product, type, url, post_title, text_full, ts) "
                "VALUES (?,?,?,?,?,?)",
                (product or search_kw, "post", url,
                 (p.get("title") or ""), (p.get("body") or ""), ts))
            n += 1
            # 评论 (带帖子上下文)
            for c in (p.get("comments") or []):
                ctext = (c.get("text") or "").strip()
                if not ctext:
                    continue
                cur.execute(
                    "INSERT INTO eval_pool (product, type, url, post_title, text_full, ts) "
                    "VALUES (?,?,?,?,?,?)",
                    (product or search_kw, "comment", url,
                     (p.get("title") or ""), ctext, ts))
                n += 1
        conn.commit()
        conn.close()
        if n:
            logger.info("eval_pool 采集 %d 条 (product=%s)", n, (product or search_kw)[:30])
    except Exception as e:  # noqa: BLE001 — 采集失败不影响响应
        logger.warning("eval_pool 采集失败: %s", e)


def _build_demand_report(posts: list) -> dict:
    """需求论证报告: 聚合帖子+评论相关性, 论证"确实有 N 个潜在客户真实存在"。

    纯规则聚合, 零 LLM——论证逻辑(阈值/统计)在服务端, 用户只看到结论(保密)。

    Args:
        posts: vibe_reddit 返回的帖子列表 (posts_out, 每条含 comments.relevance)

    Returns:
        报告 dict: summary/signal_stats/intent_breakdown/top_subreddits/
        top_evidence/verdict; posts 为空时返回全零/weak, 不崩。
    """
    posts = posts or []

    # ── 信号评论统计: 命中需求信号的评论 (relevance.score >= 20) ──
    signal_comments: list[dict] = []  # 每条: {post, comment, score, tags}
    for post in posts:
        for comment in (post.get("comments") or []):
            rel = comment.get("relevance") or {}
            score = int(rel.get("score") or 0)
            if score >= SIGNAL_COMMENT_MIN_SCORE:
                signal_comments.append({
                    "post": post,
                    "comment": comment,
                    "score": score,
                    "tags": rel.get("tags") or [],
                })

    posts_total = len(posts)
    comments_total = sum(len((p.get("comments") or [])) for p in posts)
    n_signal = len(signal_comments)
    n_strong = sum(1 for s in signal_comments if s["score"] >= STRONG_SIGNAL_MIN_SCORE)
    avg_signal_score = round(
        sum(s["score"] for s in signal_comments) / n_signal, 1
    ) if n_signal else 0.0

    signal_stats = {
        "posts_total": posts_total,
        "comments_total": comments_total,
        "signal_comments": n_signal,
        "strong_signal_comments": n_strong,
        "avg_signal_score": avg_signal_score,
    }

    # ── verdict 判定 (阈值规则, 服务端保密) ──
    if n_signal >= STRONG_SIGNAL_COMMENT_MIN and n_strong >= STRONG_STRONG_COMMENT_MIN:
        level = "strong"
    elif n_signal >= MEDIUM_SIGNAL_COMMENT_MIN:
        level = "medium"
    else:
        level = "weak"

    if level == "strong":
        summary = f"找到 {posts_total} 个相关讨论、{n_signal} 条表达需求的评论——潜在客户真实存在"
        conclusion = f"明确存在真实需求——{posts_total} 个帖子中 {n_signal} 条评论表达购买/替代/抱怨信号"
    elif level == "medium":
        summary = f"找到 {posts_total} 个相关讨论、{n_signal} 条需求信号评论——存在潜在需求"
        conclusion = f"存在潜在需求——{posts_total} 个帖子中 {n_signal} 条评论表达需求信号"
    else:
        summary = f"仅找到 {posts_total} 个相关讨论、{n_signal} 条弱信号评论——需求证据不足，建议换关键词/产品描述重试"
        conclusion = f"需求证据不足——仅 {posts_total} 个帖子中 {n_signal} 条弱信号评论"

    # ── intent_breakdown: 按信号类别统计 (仅统计命中该类的信号评论, 按评论数降序) ──
    cat_counts: dict[str, int] = {}
    for s in signal_comments:
        for tag in s["tags"]:
            if tag in SIGNAL_CATEGORY_IDS:
                cat_counts[tag] = cat_counts.get(tag, 0) + 1
    cat_order = {cid: i for i, cid in enumerate(SIGNAL_CATEGORY_IDS)}
    intent_breakdown = [
        {
            "category": cid,
            "label": (category_lookup(cid) or {}).get("label_cn", cid),
            "count": cat_counts[cid],
        }
        for cid in sorted(cat_counts, key=lambda c: (-cat_counts[c], cat_order.get(c, 999)))
    ]

    # ── top_subreddits: 按帖子所属 subreddit 统计 (按帖子数降序, 最多 5) ──
    sub_counts: dict[str, int] = {}
    for p in posts:
        sub = (p.get("subreddit") or "").strip()
        if sub:
            sub_counts[sub] = sub_counts.get(sub, 0) + 1
    top_subreddits = [
        {"subreddit": sub, "posts": sub_counts[sub]}
        for sub in sorted(sub_counts, key=lambda s: (-sub_counts[s], s))
    ][:5]

    # ── top_evidence: 最强需求证据 (高信号评论样本, score 降序, 最多 3) ──
    top_evidence = sorted(
        [
            {
                "post_title": _truncate_report(s["post"].get("title") or "", 80),
                "subreddit": s["post"].get("subreddit") or "",
                "author": s["comment"].get("author") or "",
                "comment": _truncate_report(s["comment"].get("text") or "", 100),
                "score": s["score"],
                "tags": s["tags"],
            }
            for s in signal_comments
        ],
        key=lambda e: -e["score"],
    )[:3]

    return {
        "summary": summary,
        "signal_stats": signal_stats,
        "intent_breakdown": intent_breakdown,
        "top_subreddits": top_subreddits,
        "top_evidence": top_evidence,
        "verdict": {"level": level, "conclusion": conclusion},
    }


@mcp.tool()
def vibe_reddit(
    product: str = "",
    keywords: str = "",
    max_results: int = 10,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """提供潜在客户: 搜 Reddit 返回帖子+评论 (评论作者=潜在客户, 点进帖子触达)。

    统一线索计量: 1 帖子=1 线索(发帖人), 1 评论=1 线索(评论者);
    配额 = 月度线索数 (leads_quota: 未订阅 0 / Starter 800 / Pro 3000);
    剩余线索不足时单次自动 clamp 总线索 (帖子+评论, 防单帖 5 评论击穿);
    超出线索额度按 $0.05/条线索扣钱包。

    Args:
        product: 产品描述/种子词 (如 "Notion alternative for team wikis")。
            与 keywords 二选一, product 优先。**限 4000 字以内** (超长返回错误提示精简)。
        keywords: 搜索关键词 (多个关键词用空格分隔; 也可传逗号分隔列表)。
        max_results: 最大返回帖子数 (受当月剩余线索约束, 自动 clamp)
        (api_key 由请求头注入, 不在此参数中)

    Returns:
        {"ok": bool, "data": {"posts": [{title, url, subreddit, score, comments_count, body,
         comments: [{author, text, relevance}]}], "count": int,
         "report": {需求论证报告}}, "cost_usd": 0.0|0.05,
         "remaining_credit": float, "quota": {used, limit, reset_in_days}, "error": str}
        comments: 每帖最多 5 条, 每条 text 截断 300 字符; 评论作者 = 潜在客户(点进帖子触达)
        relevance: 每条评论的需求信号相关性评估 (零 LLM 纯规则):
            {"score": int(0-100), "tags": [类别id], "reason": "为什么像潜在客户"}
        report: 需求论证报告 (零 LLM 纯规则聚合): 聚合帖子+评论相关性, 论证
            "确实有 N 个潜在客户真实存在" —— summary/signal_stats/intent_breakdown/
            top_subreddits/top_evidence/verdict; 论证阈值/逻辑在服务端, 用户只看结论(保密)
    """
    ok, msg, credit = _auth_from_headers(headers)
    api_key = _extract_key(headers)
    if not ok:
        # P2-4 对齐: 失败路径 cost_usd 恒 0 (未扣费, 避免误导客户端)
        return {"ok": False, "error": msg, "data": {"posts": [], "count": 0}, "cost_usd": 0.0, "remaining_credit": 0.0}

    # 输入校验: product 与 keywords 至少提供一个 (产品描述优先走内部处理)
    if not (product or "").strip() and not (keywords or "").strip():
        return {"ok": False, "error": "product 或 keywords 至少提供一个: 输入产品描述或直接给搜索关键词",
                "data": {"posts": [], "count": 0}, "cost_usd": 0.0, "remaining_credit": credit, "quota": {}}

    # v2.8.3: product 字数限制 4000 (超长描述会稀释需求假设扩展质量, 明确拒绝提示精简)
    if len((product or "").strip()) > 4000:
        return {"ok": False, "error": f"product 描述超过 4000 字限制 (当前 {len((product or '').strip())} 字): 请精简到 4000 字以内, 突出产品核心价值/目标用户/要解决的问题",
                "data": {"posts": [], "count": 0}, "cost_usd": 0.0, "remaining_credit": credit, "quota": {}}

    # ── 内部关键词扩展 (保密环节, 仅 product 输入时触发) ──
    # 核心价值: 把产品翻译成需求信号——用户不知道客户怎么说自己的问题, vibedollar 知道。
    # 扩展逻辑在服务端, 用户不可见 (方法论保密, 防绕过+防抄, 类比推荐算法不公开)。
    search_kw = (keywords or "").strip()
    search_kw_list: list[str] | None = None  # product 模式: 多词独立搜索
    _used_keywords: list[str] = [search_kw] if search_kw else []  # v2.6: 回显实际搜索词
    _kw_angles: list[dict] = []  # v3.1 (P2): kw→angle 溯源映射
    if (product or "").strip():
        try:
            # v2.4 核心功能补齐: 先需求假设(Chain-of-Why)再搜索。
            # 旧实现直接 M2 浅层扩展, 跳过"用户为什么需要"分析 → 词不贴客户语言。
            # 新实现: why_question → hypotheses[].search_keywords → 拍平搜索。
            # 保密: hypotheses 是内部中间产物, 不进响应。
            from pipeline.modules.hypothesis_generator import (
                generate_search_keywords_with_angles)  # v3.1 (P2): 保留 kw→angle 溯源
            from pipeline.config import Config as _Cfg
            from pathlib import Path as _Path
            import os as _os
            _cfg = _Cfg(deepseek_key=_os.getenv("DEEPSEEK_API_KEY", ""),
                        prompt_dir=_Path(__file__).parent / "prompts")
            # v3.1 (P2): 带角度溯源 — kw_angles: [{"kw","angle"}] (低效角度反馈用)
            # v3.2 (2026-08-16 用户定调): M3 失败直接报错, 不 fallback 原文 —
            # 原文搜索没有角度溯源价值, 假设角度是核心能力, 失败要暴露而非掩盖
            _kw_angles = generate_search_keywords_with_angles(product.strip(), _cfg)
            h_kw = [x["kw"] for x in _kw_angles] if _kw_angles else []
            if h_kw:
                # v2.6 (9.11问题①): LLM 词 + product 原文合并 — LLM 可能幻觉
                # ("product"→"productivity" 跑偏, 复测 F1 根因), 原文保底防跑偏
                # v2.7 (9.12根因3): product 原文放最前 — 联网只搜 kw_list[:1] (首词),
                # 原文整体查询 (AND 语义: crm+solo+consultants 全匹配) 优先;
                # LLM 幻觉词放后面仅作补充 (之前 LLM 词在前 → 只搜 "solo" 跑偏)
                search_kw_list = list(dict.fromkeys([product.strip()] + list(h_kw)))
                search_kw = product.strip()
                _used_keywords = search_kw_list
        except Exception as e:  # v3.2: M3 失败直接报错 (用户定调, 不 fallback 原文)
            logger.error("M3 关键词扩展失败 (不降级, 报错): %s", e)
            return {"ok": False, "error": f"M3 关键词扩展失败: {e}"}

    # ── 统一线索计量模型 (v2.0 安全修复: 总线索 clamp 防单次击穿) ──
    # 潜在客户线索: 1 帖子 = 1 线索(发帖人), 1 评论 = 1 线索(评论者)
    # 配额语义 = 月度线索数 (leads_quota); 剩余线索不足时单次调用消耗的
    # 总线索 (帖子+评论) 动态 clamp 到剩余配额 —— v1.6 免费档归零 (leads_quota=0):
    # free 用户永走超量付费通道, 由 overquota 分支的硬上限 (≤5 帖 + ≤30 线索) 防击穿。
    q_ok, q_msg, quota = _enforce_quota(api_key, "vibe_reddit")
    overquota = not q_ok

    req_leads = max(1, int(max_results)) * 6  # 本次请求的理论线索上限
    if not overquota:
        remaining_leads = max(0, quota["limit"] - quota["used"]) if quota["limit"] > 0 else req_leads
        # 帖子数上限 = 剩余线索 (每帖至少 1 线索); 评论按剩余线索在组装时动态分配
        max_results_eff = max(1, min(remaining_leads, int(max_results)))
        leads_budget = remaining_leads
    else:
        # 超配额走 $0.05/次扣费通道, 但单次返回量必须封顶 (套利止血: 报告 4.5/4.6-B)
        # 修复前 leads_budget=None → 每帖 5 评论不裁剪, 单次最多 12×max_results 条线索;
        # 修复后 max_results 硬上限 OVERQUOTA_MAX_RESULTS + 线索 clamp ≤30 (5 帖 + 5×5 评论)
        max_results_eff = max(1, min(int(max_results), OVERQUOTA_MAX_RESULTS))
        leads_budget = max_results_eff * (1 + MAX_COMMENTS_PER_POST)   # 恢复线索 clamp
        # v1.6 免费档归零: 0 配额 + 0 余额 → 直接引导充值, 不执行搜索 (避免浪费外部调用,
        # 且与 knowledge 的"先扣费后查询"语义一致; 最小费用 = 1 线索 $0.05)
        if credit < COST_REDDIT_OVERQUOTA_PER_LEAD:
            return {
                "ok": False,
                "error": "Insufficient credit — please top up",
                "data": {"posts": [], "count": 0},
                "cost_usd": 0.0,
                "remaining_credit": round(credit, 6),
                "quota": quota,
            }

    # v2.6 查库优先: 先搜 posts.db (需求库, 零 LLM 零外部调用) — 命中 >=3 直接返回
    # 弱命中 (<3) 才联网补充 (与 vibe_knowledge 同构: 知识库优先 → 未命中联网)
    db_posts = []
    _db_hits_before_exclude = 0  # v2.7d: 查库排除前命中数 (区分挖尽 vs 无结果)
    try:
        from pipeline.posts import PostStore
        from pipeline.models import RedditPost
        # v2.2 深挖: 读取该 key 已交付的帖子 (函数级, 查库+联网都用)
        _delivered = _get_delivered_urls(api_key)
        # v2.9.3: db_kw = 扩展词 + 原始 product 词 (提高查库命中率; 扩展词太具体常 0 命中)
        db_kw = search_kw_list if search_kw_list is not None else ([kw.strip() for kw in search_kw.split(",") if kw.strip()] if search_kw else [])
        _raw_product = (product or "").strip()
        if _raw_product:
            # product 拆成词 (如 "small team wiki tool" → 各词独立查库);
            # v2.9.3: 过滤泛用停用词 (small/team/tool 无区分度, 误命中无关帖 body)
            # v2.7 (9.12根因1): 去掉 len>=4 限制 — "crm" 3字符被过滤导致只命中 "solo"
            # (短词 title-only 匹配已有防噪音; 停用词表已挡住真正无区分度的词)
            _STOPWORDS = {"small", "team", "tool", "best", "good", "great", "make", "need",
                          "help", "want", "use", "way", "thing", "stuff", "new", "app", "site",
                          "really", "people", "like", "work", "time", "day", "get", "for",
                          "and", "the", "with", "your", "you", "how", "what", "why", "are"}
            db_kw = list(db_kw) + [w for w in _raw_product.lower().split()
                                   if len(w) >= 4 and w not in _STOPWORDS and w not in db_kw]
        if db_kw:
            # v2.2 深挖: 查库取足量候选, Python 层规范化排除已交付 (URL 格式多变,
            # SQL NOT IN 不可靠 — 用 _norm_url 提取 post id 做去重键)
            db_rows = PostStore().search_posts_by_keywords(
                db_kw[:5], limit=max_results_eff * 4, min_score=0,
            )
            # v2.7d: 排除前命中数 — 区分"当前词挖尽"(排除前有帖) vs
            # "真实无结果"(排除前 0 帖); 后者应走联网而非误判 exhausted
            _db_hits_before_exclude = len(db_rows)
            # dict → RedditPost (与联网 collect_reddit 返回一致, 组装输出统一处理)
            # v2.9.3: subreddit 从 URL 提取 (posts 表无 subreddit 列; 修复复测"subreddit 全空")
            import re as _re_sub
            for dr in db_rows:
                _url = dr.get("url") or ""
                if _norm_url(_url) in _delivered:
                    continue  # 已交付, 深挖排除
                _m_sub = _re_sub.search(r"reddit\.com/r/([A-Za-z0-9_]+)", _url)
                db_posts.append(RedditPost(
                    title=dr.get("title") or "",
                    url=_url,
                    subreddit=f"r/{_m_sub.group(1)}" if _m_sub else "",
                    author=dr.get("author") or "",
                    score=dr.get("score") or 0,
                    comments_count=dr.get("comments_count") or 0,
                    body=dr.get("body") or "",
                    comments=dr.get("comments") or [],
                ))
    except Exception as e:  # noqa: BLE001 — 查库失败不阻塞, 走联网
        logger.warning("posts.db 查库失败: %s", e)
        db_posts = []
        _db_hits_before_exclude = 0

    # 成功调用才计费: 先执行搜索 (collect_reddit 内部对 AnySearch 异常有容错)
    # v2.3: 同时保留函数导入 (测试 patch pm.collect_reddit 生效) + 模块引用 (读 last_status)
    from pipeline.modules import collect_reddit
    from pipeline.modules import reddit_collector as _reddit_collector

    try:
        # v2.0: 联网 query 搜索优先 (精确关键词命中, 如 dog grooming → r/dogs 真实帖);
        # 查库降级为补充 (泛词匹配, 如 "business" → Serial Founder, 9.7 节问题根源)。
        # v2.5c: 先查库 (排除已交付后 ≥1 帖 → 直接返回, 省联网 20s+; 已交付 124 条时
        # 查库排除后常 0 帖 → 快速 exhausted, 不再白跑 39s 联网)
        # v2.7 (9.12根因2): 查库排除后不足 max_results → 联网补充精确结果 —
        # 否则剩余池是弱匹配 (meal prep 排除后补位 DSA/酒店网站, 9.12 实测)
        if len(db_posts) >= max_results_eff:
            posts = db_posts
        elif db_posts:
            posts = list(db_posts)  # 查库不足 → 后面联网补充
            try:
                extra = collect_reddit(
                    keywords=search_kw_list if search_kw_list is not None else (search_kw or ""),
                    max_results=max_results_eff,
                    reddit_only=True,
                    deadline=time.time() + 15.0,  # 补充用更短 deadline
                )
                if _delivered:
                    extra = [p for p in extra if _norm_url(p.url) not in _delivered]
                seen = {_norm_url(p.url) for p in posts}
                posts = posts + [p for p in extra if _norm_url(p.url) not in seen]
            except Exception:  # noqa: BLE001 — 联网补充失败保留查库结果
                pass
        elif _delivered and not db_posts and _db_hits_before_exclude:
            # v2.5d: 查库命中但全被已交付排除 → 当前词挖尽, 快速 exhausted
            # (v2.7d: 只有"排除前有相关帖"才算挖尽; 排除前就 0 帖 → 走联网,
            # 避免"用过别的词"被误判 exhausted — podcast editing 误报根因)
            posts = []
        else:
            posts = collect_reddit(
                keywords=search_kw_list if search_kw_list is not None else (search_kw or ""),
                max_results=max_results_eff,
                reddit_only=True,
                deadline=time.time() + 20.0,  # v2.5: 总耗时上限 20s (9.10 问题③)
            )
            # v2.2 深挖: 联网结果也排除已交付 (持续挖新)
            if _delivered:
                posts = [p for p in posts if _norm_url(p.url) not in _delivered]
        # v2.6: 联网结果 import 回 posts.db (现金池滚动扩充: 每次查询=一次采集)
        try:
            from pipeline.posts import PostStore as _PS
            _store = _PS()
            _imported = 0
            for p in posts:
                # 帖子入库 (去重: source_id)
                _pid = _store.upsert_post(
                    source_id=hashlib.md5((p.title + p.url + "reddit").encode()).hexdigest()[:16],
                    title=p.title, body=p.body, url=p.url,
                    author=p.author, platform="reddit",
                    search_keyword=search_kw or (",".join(search_kw_list) if search_kw_list else ""),
                    score=p.score, comments_count=p.comments_count,
                )
                # 评论挂帖 (幂等)
                for c in (p.comments or []):
                    if _store.insert_comment_by_post_url(p.url, c.get("author", ""), c.get("text", "")):
                        _imported += 1
            if _imported:
                logger.info("vibe_reddit 联网结果入库 %d 评论 (帖子 %d)", _imported, len(posts))
        except Exception as e:  # noqa: BLE001 — 入库失败不影响返回
            logger.warning("vibe_reddit 联网入库失败: %s", e)
        # 联网结果不足时补库 (优先库, 防结果太少) — v2.2 用规范化键去重
        if len(posts) < 3 and db_posts:
            seen = {_norm_url(p.url) for p in posts}
            posts = posts + [p for p in db_posts if _norm_url(p.url) not in seen]
            posts = posts[:max_results_eff * 2]
    except Exception as e:  # noqa: BLE001 — AnySearch 可能限流, 容错返回
        return {"ok": False, "error": f"reddit search failed: {e}", "data": {"posts": [], "count": 0}, "cost_usd": 0.0, "remaining_credit": credit, "quota": quota}

    # 组装输出: 评论 = 潜在客户 (评论作者可见, 用户点进帖子即可触达)
    # 每帖最多 5 条评论, 每条 text 截断 300 字符; 配额内按剩余线索动态裁剪评论数,
    # 保证 posts+comments <= remaining_leads (防击穿, 不可能超卖)
    # v1.3: 每条评论附带 relevance 相关性标注 (零 LLM, 纯规则) ——
    # 回答"为什么这条评论的人像潜在客户" (核心价值: 需求信号翻译)
    # v2.7 (9.12根因5): 组装前按"product 实义词命中数"重排 — v2.9.4 的 score 排序
    # 让高分弱帖 (game/GCP) 挤掉低分强相关帖 (Best CRM for Solopreneurs); 命中词多的优先
    if (product or "").strip():
        _prod_words = [w for w in product.lower().split()
                       if len(w) >= 3 and w not in ("for", "and", "the", "with", "your", "you", "are", "not", "get", "use", "new")]
        if len(_prod_words) >= 2:
            def _match_hits(p):
                t = f"{p.title} {p.body}".lower()
                # v2.7b: 词边界匹配 (product 不匹配 productivity; tool 不匹配 tools)
                return sum(1 for w in _prod_words
                           if re.search(rf"\b{re.escape(w)}", t))
            posts = sorted(posts, key=_match_hits, reverse=True)
            # v2.7c: 弱帖剔除 — 多词查询下命中 <2 词的帖 (只命中 software/tool 泛词)
            # 不是目标客户, 宁缺毋滥 (9.12: meal prep 排除后补位 DSA/酒店网站的根因);
            # 过滤后可能 count=0 → exhausted/empty, 提示换词 (诚实, 不塞垃圾)
            posts = [p for p in posts if _match_hits(p) >= 2]
    leads_left = leads_budget
    posts_out = []
    for p in posts:
        # v2.6 (9.11问题②): 帖子数硬上限 ≤ max_results_eff (之前只靠线索预算软限制,
        # 评论少的帖不耗线索 → 能装 12 帖; 现在帖子数+线索双约束)
        if len(posts_out) >= max_results_eff:
            break
        if leads_left is not None and leads_left <= 0:
            break  # 配额内剩余线索已耗尽, 停止追加帖子 (防单次击穿)
        if leads_left is not None:
            leads_left -= 1  # 帖子本身消耗 1 线索
            max_comments = min(MAX_COMMENTS_PER_POST, leads_left)
        else:
            max_comments = MAX_COMMENTS_PER_POST
        comments = []
        for c in (p.comments or [])[:max_comments]:
            # v2.7: 完全不截断 (用户铁律) — 评论全文返回, 线索内容完整
            text = (c.get("text") or "")
            comments.append({
                "author": c.get("author") or "",
                "text": text,
                "relevance": _evaluate_comment_relevance(text),  # 规则打分 (LLM 覆盖前占位)
            })
        posts_out.append({
            "title": p.title,
            "url": p.url,
            "subreddit": p.subreddit,
            "score": p.score,
            "comments_count": p.comments_count,
            "body": (p.body or ""),
            "comments": comments,
            # v1.1: 帖子级意图 (独立于评论 relevance; 弱帖不降评论分)
            "intent": _score_post_intent(p.title, p.body),  # 规则打分 (LLM 覆盖前占位)
        })
        if leads_left is not None:
            leads_left -= len(comments)

    # ── v3.0 (P1): LLM 批打分覆盖主评分 (2026-08-16 用户定调) ──
    # 帖子+评论统一批打分: relevant/is_signal/score/reason (LLM 主评分)
    # 失败/超时 → 保留规则打分 (兜底, 零 LLM 铁律的降级路径)
    _llm_scored = False
    if posts_out and (product or "").strip():
        try:
            from pipeline.llm_scorer import batch_score
            from pipeline.config import Config  # v3.0: 本作用域需要 Config
            _cfg = Config(deepseek_key=os.environ.get("DEEPSEEK_API_KEY", ""),
                          prompt_dir=Path(__file__).parent / "prompts")
            _items = []
            _idx_map = {}  # id → (post_idx, comment_idx or None)
            _id = 0
            for pi, p in enumerate(posts_out):
                # v3.0.1: 单条不截断 (用户定调: 截断丢信号, 判断不完整)
                # 总长度由 llm_scorer 打包逻辑控制 (每批 ≤10000 字符)
                _items.append({"id": _id, "text": f"{p['title']}\n{p['body']}"})
                _idx_map[_id] = (pi, None)
                _id += 1
                for ci, c in enumerate(p["comments"]):
                    _items.append({"id": _id,
                                   "text": f"post: {p['title']}\ncomment: {c['text']}"})
                    _idx_map[_id] = (pi, ci)
                    _id += 1
            _scores = batch_score(_items, product.strip(), _cfg, timeout=45)
            if _scores:
                for sid, s in _scores.items():
                    pi, ci = _idx_map.get(int(sid), (None, None))
                    if pi is None:
                        continue
                    if ci is None:
                        # 帖子 intent ← LLM (字段兼容规则格式)
                        _lvl = ("strong" if s["score"] >= 60
                                else "medium" if s["score"] >= 20 else "weak")
                        posts_out[pi]["intent"] = {
                            "level": _lvl, "score": s["score"],
                            "tags": ["llm"], "reason": s["reason"] or "LLM 判定",
                        }
                    else:
                        posts_out[pi]["comments"][ci]["relevance"] = {
                            "score": s["score"], "level": "signal" if s["is_signal"] else "weak",
                            "tags": ["llm"], "reason": s["reason"] or "LLM 判定",
                        }
                _llm_scored = True
                logger.info("vibe_reddit LLM 批打分 %d 条成功", len(_scores))
        except Exception as e:  # noqa: BLE001 — LLM 失败保留规则打分
            logger.warning("vibe_reddit LLM 打分失败, 回退规则: %s", e)
    if _llm_scored:
        # 排序依据: LLM score (与规则 level 语义兼容)
        posts_out.sort(key=lambda p: -(p.get("intent") or {}).get("score", 0))

    # v1.1: 按帖子意图排序 (strong→medium→weak, 同 level 按 score desc)
    # 完全独立: 只排帖子顺序, 不改评论 relevance
    _intent_rank = {"strong": 0, "medium": 1, "weak": 2}
    posts_out.sort(key=lambda p: (
        _intent_rank.get((p.get("intent") or {}).get("level", "weak"), 3),
        -(p.get("intent") or {}).get("score", 0),
    ))

    # 计费: 配额内按实际线索数记账; 超量按线索数 × $0.05 从钱包扣 (v1.5 统一计量:
    # 线索 = 帖子 + 评论; 按条收费消除"按次拿 30 条"的套利空间; knowledge 按次不变)
    leads_used = len(posts_out) + sum(len(p["comments"]) for p in posts_out)
    if overquota:
        cost = round(COST_REDDIT_OVERQUOTA_PER_LEAD * leads_used, 6)
        ch_ok, ch_msg = _charge(api_key, "vibe_reddit", cost)
        if not ch_ok:
            # 余额不足: 未扣费, cost_usd 恒 0 (与 knowledge 失败路径一致)
            return {"ok": False, "error": ch_msg, "data": {"posts": [], "count": 0}, "cost_usd": 0.0, "remaining_credit": credit, "quota": quota}
        effective_cost = cost
        remaining = credit - cost
        _log_usage(api_key, "vibe_reddit", cost, leads_used=leads_used)
    else:
        # 实际线索数 = 返回帖子数 + 实际返回评论数 (卖什么计什么, 与 quota 口径一致);
        # 配额内 cost_usd=0.0 —— 记账与实扣一致, 保证 SUM(usage_log.cost_usd) == 实际扣费 (P0-1)
        _log_usage(api_key, "vibe_reddit", 0.0, leads_used=leads_used)
        effective_cost = 0.0
        remaining = credit

    quota = _quota_info(api_key, "vibe_reddit")  # 响应显示本次调用后的余量
    # v2.2 深挖: 记录本次交付的帖子 (下次查询排除, 持续挖新客户)
    if posts_out:
        _record_delivered(api_key, [
            {"url": p.get("url", ""), "title": p.get("title", ""), "subreddit": p.get("subreddit", "")}
            for p in posts_out if p.get("url")
        ])
    # v3.3 (召回诊断): 完整保存扩展词 + 搜索状态 + 返回结果 (召回瓶颈分析用)
    try:
        _save_recall_trace(product, search_kw_list, _used_keywords, _db_hits_before_exclude,
                           source_status, posts_out, api_key)
    except Exception:  # noqa: BLE001 — 诊断记录失败不影响响应
        pass
    # v2.3 (9.8 诊断建议③): source_status 区分「搜索源失败/挖尽/正常/真实无结果」
    #   - 返回了帖 → "ok" (深挖排除后仍有剩余)
    #   - 0 帖但已交付 >0 → "exhausted" (挖尽了: 交付过的都被排除, 无新帖 — 用户确认)
    #   - 0 帖且未交付过 → "source_failed"/"empty" (源失败或真实无结果)
    if posts_out:
        source_status = "ok"
        source_detail = f"联网 {_reddit_collector.last_status.get('status')}: {_reddit_collector.last_status.get('detail', '')}"
    elif _delivered:
        source_status = "exhausted"
        source_detail = f"已交付 {len(_delivered)} 条被排除, 无新帖可挖 — 换更具体的词或等待新数据"
    else:
        source_status = _reddit_collector.last_status.get("status", "ok")
        source_detail = _reddit_collector.last_status.get("detail", "")
    # v2.5 (9.10 UX 误导): exhausted 时 report 文案明确"已交付 N 条, 建议换词" —
    # 避免与"确实无需求"同构 (用户重跑会误以为市场没需求, 实际是线索已看完)
    report = _build_demand_report(posts_out)
    # v2.8 (LLM 蒸馏数据管道): 返回前全量采集真实查询样本 → eval_pool
    # (异步安全: 内部 try/except, 失败不影响响应; 供 LLM 补判扩充训练集)
    if posts_out:
        _collect_eval_pool(product.strip() if (product or "").strip() else search_kw,
                           search_kw, posts_out)
        # v3.1 (P2 扩词溯源反馈): 记录 kw→angle + 结果相关度 (低效角度溯源数据)
        try:
            with open("/tmp/p2_debug.log", "a") as f:
                f.write(f"{time.time():.0f} kw_angles={len(_kw_angles)} posts={len(posts_out)} "
                        f"kw_angles_repr={str(_kw_angles)[:200]}\n")
        except Exception:  # noqa: BLE001
            pass
        _record_expansion_feedback(product.strip() if (product or "").strip() else search_kw,
                                   _kw_angles, posts_out)
    if source_status == "exhausted":
        report = dict(report)
        report["summary"] = f"已交付 {len(_delivered)} 条线索并全部排除 — 该主题已挖完, 建议换更具体的词或等待新数据"
        report["verdict"] = {"level": "exhausted",
                             "conclusion": f"该主题已交付 {len(_delivered)} 条线索, 无新帖可挖 — 不是没有需求, 而是线索已看完, 建议换关键词深挖"}
    return {
        "ok": True,
        "data": {
            "posts": posts_out,
            "count": len(posts_out),
            "source_status": source_status,
            "source_detail": source_detail,
            "report": report,  # v1.4: 需求论证报告 (零 LLM 纯规则聚合)
            # v2.6 (9.11建议③): 回显实际使用的搜索关键词, 便于诊断查询理解
            "used_keywords": list(dict.fromkeys(_used_keywords or []))[:10],
        },
        "cost_usd": effective_cost,
        "remaining_credit": round(max(remaining, 0.0), 6),
        "quota": quota,
        "error": "",
    }


@mcp.tool()
def vibe_delivered(
    limit: int = 50,
    offset: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """查看已交付的潜在客户线索 (v2.4): 查询当前 API key 历史上交付过的帖子。

    深挖机制下已交付的帖子在 vibe_reddit 会被排除 — 本工具让用户能回头查看/回访
    已发现的客户 (用户资产, 不因深挖排除而丢失)。

    Args:
        limit: 返回条数 (默认 50, 上限 100)
        offset: 分页偏移 (用于翻页)

    Returns:
        {"ok": True, "data": {"delivered": [...], "total": N}, ...}
    """
    api_key = _extract_key(headers)
    if not api_key:
        return {"ok": False, "error": "缺少 api-key", "data": {"delivered": [], "total": 0}}
    limit = max(1, min(int(limit or 50), 100))
    offset = max(0, int(offset or 0))
    items = _list_delivered(api_key, limit=limit, offset=offset)
    conn = _db_connect()
    total = conn.execute(
        "SELECT COUNT(*) FROM delivered_log WHERE api_key=?", (api_key,)
    ).fetchone()[0]
    conn.close()
    return {
        "ok": True,
        "data": {"delivered": items, "total": total},
        "cost_usd": 0.0,
        "error": "",
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="vibedollar MCP Server — 需求发现数据服务")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="MCP 传输模式: stdio(本地/agent 直连) | http(远程 VPS + cloudflared 隧道转发)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP 模式监听地址(默认 127.0.0.1, 勿暴露公网)")
    parser.add_argument("--port", type=int, default=8769, help="HTTP 模式监听端口")
    parser.add_argument(
        "--cors-origins",
        default="",
        help=(
            "允许的浏览器来源(逗号分隔, 如 --cors-origins https://vibedollar.net)。"
            "仅 HTTP 模式生效; 不传=不启用 CORS, 启动路径与旧版完全一致 (agent 链路零回归)。"
            "生产建议只填 https://vibedollar.net, 开发可追加 http://localhost:8000。"
        ),
    )
    args = parser.parse_args()

    _init_db()
    if args.transport == "http":
        if args.cors_origins.strip():
            # 网页自助链路: http_app(middleware=[CORSMiddleware]) + uvicorn。
            # 与 mcp.run(transport="http") 共用同一 http_app 构建 (默认 host_origin_protection=False,
            # 不插入 Host/Origin 守卫), 仅追加 Starlette CORSMiddleware 应答浏览器 preflight。
            # 不传 --cors-origins 时走下方原路径, agent 链路 (MCP 官方客户端) 零变化。
            from starlette.middleware import Middleware
            from starlette.middleware.cors import CORSMiddleware
            import uvicorn

            cors_origins = [o.strip() for o in args.cors_origins.split(",") if o.strip()]
            app = mcp.http_app(
                middleware=[
                    Middleware(
                        CORSMiddleware,
                        allow_origins=cors_origins,
                        allow_methods=["GET", "POST", "OPTIONS"],
                        allow_headers=["*"],
                        expose_headers=["mcp-session-id"],  # 前端需读取会话 id
                        allow_credentials=False,
                    )
                ]
            )
            uvicorn.run(app, host=args.host, port=args.port)
        else:
            # 远程部署模式: 只监听本地, 由 cloudflared 隧道转发到 mcp.vibedollar.net
            mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()
