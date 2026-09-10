"""vibedollar 境外内部接口 — 置 tier / 加额度小服务 (MCP 主服务最小改动)。

POST /internal/set_tier
  Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>
  Body:   {"api_key": "vibedollar_xxx", "tier": "starter"|"pro",
           "provider_sub_id": "VD...|sub_xxx", "provider": "wechat"|"creem"}

执行 (幂等):
  1. UPDATE api_keys SET tier=? WHERE api_key=?         (相同值无害)
  2. INSERT subscriptions (provider=req.provider, ...)   (以 provider_sub_id 去重)
     provider 默认 "wechat" (微信网关不带该字段, 零回归); 白名单 {wechat, creem}

响应契约 (架构 §3.1 ③):
  200 {"ok": true, "tier": "starter"}                  # 升档/同档 (幂等无害)
  200 {"ok": true, "tier": "pro", "tier_applied": false,
       "reason": "not_an_upgrade"}                     # 新档等级 <= 现档: 只升不降 (订阅仍记录)
  400 {"ok": false, "error": "invalid tier"}           # tier 不在白名单
  400 {"ok": false, "error": "invalid provider"}       # provider 不在白名单
  401 {"ok": false, "error": "unauthorized"}           # token 错误
  404 {"ok": false, "error": "api_key not found"}      # 网关透出给客户端 (决策 4)

P1-9 只升不降 (2026-08-13): api_keys.tier 单字段被多渠道覆盖 → 跨渠道订阅并存时
错误降级 (微信 pro + Creem starter → 覆盖成 starter)。修复: 定义 tier 等级
free < starter < pro, set_tier 仅在新档等级 > 现档时 UPDATE api_keys.tier;
降档/同档请求仍记录 subscriptions 行 (用户确实支付了新订阅, 便于对账/退款),
但 api_keys.tier 保持较高档。到期降级 (subscriptions 过期 → reconcile 置 free)
是明确降级路径, 不走本接口, 不受影响。
取舍说明 (未选"按活跃订阅聚合"方案): 聚合方案 (set_tier 读 subscriptions 表
active 最高档作为 api_keys.tier) 更精确, 但需写路径扫表 + reconcile 同步改,
复杂度高; 只升不降简单可靠, 已知边界: 用户持有 A 渠道 pro + B 渠道 starter,
A 到期后 reconcile 置 free 会忽略仍 active 的 B starter (降级过狠, 需人工/
后续聚合增强), 但比"pro 付费得 starter"安全得多, 现阶段可接受。

POST /internal/add_credit   (Welcome Credit 加额度, v1.3 新增)
  Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>   # 与 set_tier 同一把密钥
  Body:   {"api_key": "vibedollar_xxx", "amount_usd": 1.0,
           "provider": "wechat"|"creem", "provider_sub_id": "VD...|sub_xxx",
           "credit_type": "welcome_credit"|""}             # credit_type 可选, 用于每人一次限次

执行 (单事务 BEGIN IMMEDIATE):
  1. 校验 api_key 存在 (不存在 → ROLLBACK + 404)
  2. welcome_credit 每人一次限次: 该 api_key 已有 credit_type='welcome_credit' 记录
     → 幂等返回 200 不加钱 (credit_added=false, 避免 webhook 重试误报错)
  3. INSERT credit_logs ON CONFLICT(provider, provider_sub_id) DO NOTHING
     → 冲突 (重复回调) → 幂等返回 200 不加钱
  4. 首次 INSERT → UPDATE api_keys SET credit_usd = credit_usd + amount_usd
  5. COMMIT

响应契约 (设计 §2.2, 双渠道客户端已按此解析):
  200 {"ok": true, "credit_added": true,  "credit_usd": <新余额>,
       "duplicate": false}                                # 首次入账
  200 {"ok": true, "credit_added": false, "credit_usd": <当前余额>,
       "duplicate": true, "reason": "idempotent"}         # 同支付单重复回调 (幂等命中)
  200 {"ok": true, "credit_added": false, "credit_usd": <当前余额>,
       "duplicate": true, "reason": "already_used"}       # 该 api_key 已购过 welcome_credit (限次)
  400 {"ok": false, "error": "api_key required"}          # 缺 api_key
  400 {"ok": false, "error": "amount_usd must be > 0"}    # 金额非法 (非正/非数值)
  400 {"ok": false, "error": "amount_usd must be <= 200"} # 单次超上限 (P1-8 纵深防御)
  400 {"ok": false, "error": "invalid provider"}          # provider 不在白名单
  400 {"ok": false, "error": "provider_sub_id required"}  # 缺幂等键
  401 {"ok": false, "error": "unauthorized"}              # token 错误
  404 {"ok": false, "error": "api_key not found"}         # 网关透出 (决策 4 同款语义)

并发: 与 mcp_server.py 共用 data/mcp_store.db,
初始化执行 PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000; (对主服务无侵入)
credit_logs 表由本服务幂等建表 (主服务不建, 避免双写建表竞争)。

运行: uvicorn internal_api:app --host 127.0.0.1 --port 8771
"""

from __future__ import annotations

import calendar
import logging
import math
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = logging.getLogger("internal_api")

# ── 配置 (环境变量; 生产用 systemd EnvironmentFile) ─────────
INTERNAL_TOKEN = os.environ.get("VIBEDOLLAR_INTERNAL_TOKEN", "")
DB_PATH = Path(
    os.environ.get("VIBEDOLLAR_DB_PATH", str(Path(__file__).parent / "data" / "mcp_store.db"))
)

# tier 白名单与定价 (美元侧: starter $19 / pro $79 —— 2026-09-10 starter 由 $39 降为 $19;
# 人民币（微信）为**定档价** ¥99 / ¥399, 见 payment/config.py TIER_PRICES_CNY_CENTS)
ALLOWED_TIERS: frozenset[str] = frozenset({"starter", "pro"})
TIER_PRICES: dict[str, float] = {"starter": 19.0, "pro": 79.0}

# P1-9 只升不降: tier 等级 (free < starter < pro)。api_keys.tier 只朝上走,
# 到期降级由 reconcile 脚本显式置 free (见模块头部取舍说明)。
TIER_LEVELS: dict[str, int] = {"free": 0, "starter": 1, "pro": 2}

# P1-8 单次加额度上限 (USD): 与 Creem topup 上限一致 (CREEM_TOPUP_MAX_USD=200)。
# 纵深防御: 网关侧金额校验被绕过 (如 P0-1 分/元单位误判) 时, internal 侧兜底拦截。
# 现有合法流量均低于上限: wechat topup ¥1~¥1000 → $0.14~$138.89;
# Creem topup $1~$200; welcome_credit 固定 $1。
# 单次加额度上限: USD 200 (与 Creem topup 一致) / CNY 1000 (与微信充值一致)
MAX_CREDIT_AMOUNT_USD = 200.0
MAX_CREDIT_AMOUNT_CNY = 1000.0

# provider 白名单: 微信(国内, 已上线) + Creem(海外, 本期新增); 幂等去重键 = (api_key, provider, provider_sub_id)
ALLOWED_PROVIDERS: frozenset[str] = frozenset({"wechat", "creem"})
DEFAULT_PROVIDER = "wechat"
# 兼容别名: 早期版本硬编码 PROVIDER="wechat", 保留引用不破坏外部脚本
PROVIDER = DEFAULT_PROVIDER

app = FastAPI(title="vibedollar internal api", version="1.0.0")


class SetTierRequest(BaseModel):
    """内部置 tier 请求体。"""

    api_key: str
    tier: str
    provider_sub_id: str = ""  # 网关订单号 out_trade_no / Creem subscription id, 用于 subscriptions 幂等去重
    provider: str = DEFAULT_PROVIDER  # 渠道: wechat(默认, 微信网关零回归) | creem


class AddCreditRequest(BaseModel):
    """内部加额度请求体 (Welcome Credit 入账, 幂等由 credit_logs 唯一键保证)。

    2026-09-10 晚 (钱包分币种): 新增 currency + amount_cny ——
      · currency 缺省由 provider 推导 (wechat→cny / creem→usd)
      · cny → 入 `api_keys.credit_cny` (微信充值 ¥1=¥1, 不折汇率)
      · usd → 入 `api_keys.credit_usd` (Creem 按实付美元)
    """

    api_key: str
    amount_usd: float = 0.0  # 入账 USD 额度 (currency=usd 时必填 > 0)
    amount_cny: float = 0.0  # 入账 CNY 额度 (currency=cny 时必填 > 0)
    currency: str = ""  # '' = 按 provider 推导; 显式 usd | cny
    provider: str = DEFAULT_PROVIDER  # 渠道: wechat | creem (白名单, 默认 wechat)
    provider_sub_id: str = ""  # 幂等键: 微信 out_trade_no / Creem checkout|subscription id
    credit_type: str = "welcome_credit"  # 加钱场景类型: welcome_credit | ''; 默认 welcome_credit (fail-safe 限次), 普通加钱须显式传 ''


# 进程内 WAL 初始化缓存 (BugFix 2: 并发首次访问时切换 journal_mode 会 locked)
_WAL_LOCK = threading.Lock()
_WAL_INIT_DB: str | None = None  # 已执行过 WAL 切换的 DB 路径


def _init_schema(conn: sqlite3.Connection) -> None:
    """幂等建表: add_credit 依赖的 credit_logs (加钱流水 + 幂等去重)。

    主服务 mcp_server.py 不建此表, 由本服务负责, 避免双写建表竞争。
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS credit_logs (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key          TEXT NOT NULL,
            amount_usd       REAL NOT NULL,
            amount_cny       REAL DEFAULT 0,
            currency         TEXT DEFAULT 'usd',
            provider         TEXT NOT NULL,
            provider_sub_id  TEXT NOT NULL,
            credit_type      TEXT DEFAULT '',
            ts               TEXT NOT NULL,
            UNIQUE(provider, provider_sub_id)
        )"""
    )
    # 2026-09-10 晚: 老库补列 (钱包分币种)
    for _col, _ddl in (("amount_cny", "REAL DEFAULT 0"), ("currency", "TEXT DEFAULT 'usd'")):
        try:
            conn.execute(f"ALTER TABLE credit_logs ADD COLUMN {_col} {_ddl}")
        except Exception:  # noqa: BLE001 — 列已存在 (幂等)
            pass


def _ensure_wal() -> None:
    """进程内对同一 DB 只切换一次 WAL 模式。

    BugFix 2: 从非 WAL 切换 journal_mode=WAL 需 EXCLUSIVE 锁, 并发首次访问时
    SQLite 直接返回 database is locked 且不遵守 busy_timeout; 改为单连接一次性
    初始化 (double-checked lock), _connect() 仅设 busy_timeout。
    顺带在同一初始化连接内幂等建 credit_logs 表 (老库自动迁移, 无停机)。
    """
    global _WAL_INIT_DB
    if _WAL_INIT_DB == str(DB_PATH):
        return
    with _WAL_LOCK:
        if _WAL_INIT_DB == str(DB_PATH):
            return
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH))
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            _init_schema(conn)
        finally:
            conn.close()
        _WAL_INIT_DB = str(DB_PATH)


def _connect():
    """连接 DB (双后端)。

    P1 (2026-08-25 Review 6 修复): 原 sqlite3.connect(DB_PATH) — 充值/
    置 tier 写 SQLite 而主系统 (v2) 读 PG → 交易后余额/tier 不生效
    (架构脱节) → PG 模式 (VIBEDOLLAR_DB_MODE=postgres) 走 db_conn()
    与主系统同库; SQLite 模式保持原样 (回滚路径)。PgConn 兼容
    row["id"] 访问 (dict 包装) + PRAGMA 兼容桥吞掉。
    """
    if os.environ.get("VIBEDOLLAR_DB_MODE") == "postgres":
        from vibedollar_v2.pipeline.db import db_conn
        return db_conn()
    _ensure_wal()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row  # 支持 row["id"] 访问
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _now_str() -> str:
    """本地时间 %Y-%m-%dT%H:%M:%S (与 mcp_server.py 一致)。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _add_one_month(dt: datetime) -> datetime:
    """当前时间 + 1 个月 (月付订阅周期, 处理跨年/月末)。"""
    year, month = dt.year, dt.month
    month += 1
    if month > 12:
        year, month = year + 1, 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def _check_token(token: str) -> bool:
    """常量时间比较, 防时序侧信道。"""
    if not INTERNAL_TOKEN:
        return False
    return secrets.compare_digest(token or "", INTERNAL_TOKEN)


def _mask_key(api_key: str) -> str:
    """日志脱敏: 只保留前 12 位 (与 mcp_server._mask 同口径), 禁止记录完整 key。"""
    key = (api_key or "").strip()
    return f"{key[:12]}***" if key else ""


@app.post("/internal/set_tier")
def set_tier(
    req: SetTierRequest,
    x_internal_token: str = Header(default="", alias="X-Internal-Token"),
) -> JSONResponse:
    """置 tier: 校验 token → tier 白名单 → 只升不降 UPDATE api_keys → INSERT subscriptions (幂等)。

    P1-9: 新档等级 > 现档才更新 api_keys.tier; 同档/降档保持较高档 (订阅仍记录),
    返回 tier_applied=false + reason=not_an_upgrade (200 ok, 网关不重试)。
    """
    if not _check_token(x_internal_token):
        return JSONResponse(status_code=401, content={"ok": False, "error": "unauthorized"})

    api_key = (req.api_key or "").strip()
    tier = (req.tier or "").strip().lower()
    provider = (req.provider or "").strip().lower()
    if not api_key:
        return JSONResponse(status_code=400, content={"ok": False, "error": "api_key required"})
    if tier not in ALLOWED_TIERS:
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid tier"})
    if provider not in ALLOWED_PROVIDERS:
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid provider"})

    conn = _connect()
    try:
        # ① 读当前 tier (P1-9 只升不降基准: api_keys.tier 是单值缓存, 取现值为准)
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=?", (api_key,)
        ).fetchone()
        if row is None:
            # 决策 4: api_key not found → 404, 网关透出给客户端
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "api_key not found"}
            )

        # ② 只升不降: 新档等级 <= 现档 → 不覆盖 api_keys.tier (订阅仍记录,
        #    用户确实支付了新订阅, 便于对账/退款); 升档才 UPDATE。
        #    到期降级由 reconcile 脚本显式执行, 不走本接口。
        current_tier = str(row[0] or "free").strip().lower()
        if current_tier not in TIER_LEVELS:
            current_tier = "free"
        tier_applied = TIER_LEVELS.get(tier, TIER_LEVELS["free"]) > TIER_LEVELS[current_tier]
        effective_tier = tier if tier_applied else current_tier
        if tier_applied:
            conn.execute(
                "UPDATE api_keys SET tier=? WHERE api_key=?", (tier, api_key)
            )

        # ③ INSERT subscriptions (provider=req.provider), 幂等去重:
        #    provider_sub_id 优先; 无则按 api_key+provider 更新最新一条
        provider_sub_id = (req.provider_sub_id or "").strip()
        if provider_sub_id:
            row = conn.execute(
                "SELECT id FROM subscriptions WHERE api_key=? AND provider=? AND provider_sub_id=?",
                (api_key, provider, provider_sub_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM subscriptions WHERE api_key=? AND provider=? ORDER BY id DESC LIMIT 1",
                (api_key, provider),
            ).fetchone()

        now = _now_str()
        period_end = _add_one_month(datetime.now()).strftime("%Y-%m-%dT%H:%M:%S")
        price_usd = TIER_PRICES.get(tier, 0.0)

        if row:
            conn.execute(
                """UPDATE subscriptions SET tier=?, status='active', provider_sub_id=?,
                       current_period_end=?, plan_price_usd=? WHERE id=?""",
                (tier, provider_sub_id, period_end, price_usd, row["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO subscriptions
                   (api_key, tier, status, provider, provider_sub_id,
                    current_period_start, current_period_end, plan_price_usd, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    api_key, tier, "active", provider, provider_sub_id,
                    now, period_end, price_usd, now,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    if tier_applied:
        return JSONResponse(status_code=200, content={"ok": True, "tier": tier})
    # 只升不降命中 (同档/降档): 仍回 200 ok (网关视为成功, 不触发重试/告警风暴),
    # tier 返回有效档 (较高档), tier_applied=false + reason 供调用方区分
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "tier": effective_tier,
            "tier_applied": False,
            "reason": "not_an_upgrade",
        },
    )


@app.post("/internal/add_credit")
def add_credit(
    req: AddCreditRequest,
    x_internal_token: str = Header(default="", alias="X-Internal-Token"),
) -> JSONResponse:
    """加额度: 校验 token → 参数白名单 → 单事务 (BEGIN IMMEDIATE) 入账 credit_logs + api_keys.credit_usd。

    幂等三层 (顺序与设计 §2.2 一致: 幂等键先行, 限次键次之):
      1. credit_logs UNIQUE(provider, provider_sub_id): 同渠道同支付单只入账一次
         → 同单重复回调返回 duplicate/reason=idempotent (不加钱, 不误报"已购")
      2. welcome_credit 每人一次限次 (策略 B): credit_type='welcome_credit' 且该 api_key
         已有 welcome_credit 记录 → ROLLBACK 本单 INSERT → duplicate/reason=already_used
         (避免 webhook 重试误报错; already_used 供渠道侧告警人工退款)
      3. 单事务: INSERT credit_logs + UPDATE api_keys 原子提交; UPDATE 0 行 ROLLBACK,
         保证"流水有记录但钱没加上"的永久漏发场景不会发生
    """
    if not _check_token(x_internal_token):
        return JSONResponse(status_code=401, content={"ok": False, "error": "unauthorized"})

    api_key = (req.api_key or "").strip()
    provider = (req.provider or "").strip().lower()
    provider_sub_id = (req.provider_sub_id or "").strip()
    credit_type = (req.credit_type or "").strip()
    amount_usd = req.amount_usd
    amount_cny = req.amount_cny
    # 2026-09-10 晚: 币种 (缺省按渠道推导) + 金额白名单 (各币种分别校验)
    currency = (req.currency or "").strip().lower()
    if currency not in ("usd", "cny", ""):
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid currency"})
    if not currency:
        currency = "cny" if provider == "wechat" else "usd"
    amount = amount_cny if currency == "cny" else amount_usd

    if not api_key:
        return JSONResponse(status_code=400, content={"ok": False, "error": "api_key required"})
    if not (isinstance(amount, (int, float)) and math.isfinite(amount) and amount > 0):
        return JSONResponse(
            status_code=400,
            content={"ok": False,
                     "error": f"amount_{currency} must be > 0"})
    limit_amt = MAX_CREDIT_AMOUNT_CNY if currency == "cny" else MAX_CREDIT_AMOUNT_USD
    if amount > limit_amt:
        # P1-8: 单次加额度上限 (纵深防御, 与网关侧上限一致)。
        # 网关侧金额校验被绕过 (如单位误判 100 分当 100 元) 时在此兜底拦截。
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": f"amount_{currency} must be <= {limit_amt:g}",
            },
        )
    if provider not in ALLOWED_PROVIDERS:
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid provider"})
    if not provider_sub_id:
        return JSONResponse(status_code=400, content={"ok": False, "error": "provider_sub_id required"})

    conn = _connect()
    try:
        # P1-2 (2026-08-25 Review 10): BEGIN IMMEDIATE 是 SQLite 写锁语义 —
        # PG 无此修饰符 (syntax error → 充值 500 永久重试)。PG 模式跳过
        # (psycopg2 非 autocommit execute 即开事务, commit 生效 — set_tier 已验证);
        # SQLite 模式保持显式事务 (Python 3.11/3.12 默认行为差异防护)
        if os.environ.get("VIBEDOLLAR_DB_MODE") != "postgres":
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
        try:
            # ① 校验 api_key 存在 (先查后写, 避免无谓写流水)
            row = conn.execute(
                "SELECT credit_usd, credit_cny FROM api_keys WHERE api_key=?", (api_key,)
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return JSONResponse(
                    status_code=404, content={"ok": False, "error": "api_key not found"}
                )
            balance = float((row["credit_cny"] if currency == "cny" else row["credit_usd"]) or 0.0)

            # ② INSERT credit_logs (幂等键先行: 同 provider+provider_sub_id 只入一次)
            cur = conn.execute(
                """INSERT INTO credit_logs (api_key, amount_usd, amount_cny, currency,
                                            provider, provider_sub_id, credit_type, ts)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(provider, provider_sub_id) DO NOTHING""",
                (api_key, (amount if currency == "usd" else 0.0),
                 (amount if currency == "cny" else 0.0), currency,
                 provider, provider_sub_id, credit_type, _now_str()),
            )
            if cur.rowcount == 0:
                # 同支付单重复回调 → 幂等命中, 不加钱 (回 200, 防 webhook 重试误报错)
                conn.execute("ROLLBACK")
                logger.info(
                    "add_credit duplicate api_key=%s provider=%s", _mask_key(api_key), provider
                )
                return JSONResponse(
                    status_code=200,
                    content={
                        "ok": True,
                        "credit_added": False,
                        "currency": currency,
                        "credit": round(balance, 6),
                        "credit_usd": round(float(row["credit_usd"] or 0.0), 6),
                        "credit_cny": round(float(row["credit_cny"] or 0.0), 6),
                        "duplicate": True,
                        "reason": "idempotent",
                    },
                )

            # ③ welcome_credit 每人一次限次 (策略 B, 本单 INSERT 已落, 命中则回滚)
            if credit_type == "welcome_credit":
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM credit_logs WHERE api_key=? AND credit_type='welcome_credit'",
                    (api_key,),
                ).fetchone()[0]
                if cnt > 1:
                    # 已购过 (含本单, 故 >1): 限次命中 → 回滚本单流水, 不加钱
                    conn.execute("ROLLBACK")
                    logger.info(
                        "add_credit welcome_credit_already_used api_key=%s", _mask_key(api_key)
                    )
                    return JSONResponse(
                        status_code=200,
                        content={
                            "ok": True,
                            "credit_added": False,
                            "currency": currency,
                            "credit": round(balance, 6),
                            "credit_usd": round(float(row["credit_usd"] or 0.0), 6),
                            "credit_cny": round(float(row["credit_cny"] or 0.0), 6),
                            "duplicate": True,
                            "reason": "already_used",
                        },
                    )

            # ④ UPDATE api_keys (对应币种钱包累加; 理论上必命中, 双保险仍回滚防漏发)
            if currency == "cny":
                cur2 = conn.execute(
                    "UPDATE api_keys SET credit_cny = credit_cny + ? WHERE api_key=?",
                    (amount, api_key),
                )
            else:
                cur2 = conn.execute(
                    "UPDATE api_keys SET credit_usd = credit_usd + ? WHERE api_key=?",
                    (amount, api_key),
                )
            if cur2.rowcount == 0:
                conn.execute("ROLLBACK")
                return JSONResponse(
                    status_code=404, content={"ok": False, "error": "api_key not found"}
                )

            # ⑤ 读新余额并 COMMIT (两个钱包都回, 便于调用方核对)
            _nrow = conn.execute(
                "SELECT credit_usd, credit_cny FROM api_keys WHERE api_key=?", (api_key,)
            ).fetchone()
            new_balance = float(
                (_nrow["credit_cny"] if currency == "cny" else _nrow["credit_usd"]) or 0.0)
            new_usd = float(_nrow["credit_usd"] or 0.0)
            new_cny = float(_nrow["credit_cny"] or 0.0)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    finally:
        conn.close()

    logger.info(
        "add_credit ok api_key=%s provider=%s currency=%s amount=%s",
        _mask_key(api_key), provider, currency, amount,
    )
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "credit_added": True,
            "currency": currency,
            "credit": round(new_balance, 6),
            "credit_usd": round(new_usd, 6),
            "credit_cny": round(new_cny, 6),
            "duplicate": False,
        },
    )
