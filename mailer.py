"""vibedollar 邮件发送模块 (注册验证码)。

安全修复 (防批量注册白嫖 $1) 的配套模块: 用 SMTP 发送 6 位数字验证码。

生产故障修复 (2026-08): QQ 邮箱拒绝境外 IP 发信
  (实测日志: `502 Invalid input from 43.160.214.151 to qq.com`, 风控)。
  新增「国内 VPS 发信代理」模式: 配置 MAIL_PROXY_URL 后, 发信改走国内代理
  端点 (mailproxy 服务, 由国内 IP 直连 smtp.qq.com); 未配置时行为不变 (直连 SMTP)。

配置全部从环境变量读取, 代码不含真实凭据 (部署方在 .env/服务环境配):
  SMTP_HOST        SMTP 服务器地址 (直连模式必填; 未配置时 send 返回 False, 功能降级不崩)
  SMTP_PORT        SMTP 端口 (默认 465; 465=SSL, 587=STARTTLS, 其他按 STARTTLS 处理)
  SMTP_USER        SMTP 登录用户名 (直连模式必填)
  SMTP_PASS        SMTP 登录密码 (直连模式必填)
  MAIL_FROM        发件人地址 (可选, 默认 = SMTP_USER)
  MAIL_PROXY_URL   国内发信代理端点 (可选; 配置后发信走代理,
                   如 https://pay.keyievolution.fun/api/mail/send)
  MAIL_PROXY_TOKEN 发信代理鉴权 token (可选; 配 MAIL_PROXY_URL 时必须,
                   与代理侧 .env 的 MAIL_PROXY_TOKEN 一致)

任何异常都不向上抛出: send_verification_code / send_mail 一律返回 bool
(False = 失败/未配置)。
"""

import logging
import os
import smtplib
import ssl
from email.mime.text import MIMEText
from email.utils import formataddr

import httpx

logger = logging.getLogger(__name__)

VERIFICATION_CODE_TTL_MINUTES = 10  # 与 mcp_server.VERIFICATION_TTL_MINUTES 保持一致
SMTP_TIMEOUT_SECONDS = 10           # SMTP 连接/收发超时, 防止 SMTP 卡死工具调用
MAIL_PROXY_TIMEOUT_SECONDS = 15     # 代理 HTTP 连接/收发超时, 防止卡死工具调用

# 代理模式复用连接 (懒加载; 测试可 monkeypatch _get_http_client 注入 MockTransport 客户端)
_proxy_http_client: httpx.Client | None = None

# 2026-09-12 修复 (通知邮件从未送达的事故): 兜底加载 .env —— 原实现只读进程环境变量,
# 而只有配了 `EnvironmentFile=/opt/vibedollar/.env` 的服务 (mcp-server) 才有 SMTP_*;
# v3-backend (跑每日"候选积压通知") 没配 → 每天都是 "mailer 未配置 ... 跳过发送",
# 通知台账 notification_log 恒 0 行, 而日志只有一行警告, 没人发现。
# 现在: 取不到配置时读 .env 补齐 (不覆盖已有环境变量); 路径可用 VIBEDOLLAR_ENV_FILE 覆盖。
_ENV_LOADED = False


def _load_env_file() -> None:
    """把仓库 .env 里的键值补进 os.environ (仅补齐缺失项; 幂等, 失败静默)。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    path = os.getenv("VIBEDOLLAR_ENV_FILE") or "/opt/vibedollar/.env"
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                # 只补齐缺失项; 已有环境变量优先 (systemd EnvironmentFile 仍是最权威来源)
                if k and k not in os.environ:
                    os.environ[k] = v.strip().strip('"').strip("'")
    except Exception:  # noqa: BLE001 — 读不到 .env 不影响"环境变量已配好"的场景
        pass


def _env(key: str) -> str:
    """读配置: 先环境变量, 缺了才尝试 .env 兜底。"""
    v = (os.getenv(key) or "").strip()
    if v:
        return v
    _load_env_file()
    return (os.getenv(key) or "").strip()


def _smtp_config() -> dict:
    """从环境变量读取 SMTP 配置 (不含真实凭据硬编码); 缺失时回退 .env。"""
    host = _env("SMTP_HOST")
    try:
        port = int(_env("SMTP_PORT") or "465")
    except (TypeError, ValueError):
        port = 465
    user = _env("SMTP_USER")
    password = _env("SMTP_PASS")
    mail_from = _env("MAIL_FROM") or user
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "mail_from": mail_from,
    }


def _connect_smtp(cfg: dict) -> smtplib.SMTP:
    """建立 SMTP 连接并登录。

    465 端口用 SSL (SMTP_SSL); 587 及其它端口用 STARTTLS (SMTP + starttls)。
    统一超时 SMTP_TIMEOUT_SECONDS。
    """
    port = int(cfg["port"])
    if port == 465:
        context = ssl.create_default_context()
        server = smtplib.SMTP_SSL(cfg["host"], port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(cfg["host"], port, timeout=SMTP_TIMEOUT_SECONDS)
        server.starttls()
    if cfg["user"]:
        server.login(cfg["user"], cfg["password"])
    return server


def _proxy_config() -> dict:
    """从环境变量读取发信代理配置 (URL + token); 缺失时回退 .env。"""
    url = _env("MAIL_PROXY_URL")
    token = _env("MAIL_PROXY_TOKEN")
    return {"url": url, "token": token}


def _get_http_client() -> httpx.Client:
    """返回复用的 httpx.Client (测试可替换为 MockTransport 客户端以零网络断言)。"""
    global _proxy_http_client
    if _proxy_http_client is None:
        _proxy_http_client = httpx.Client(timeout=MAIL_PROXY_TIMEOUT_SECONDS)
    return _proxy_http_client


def _send_via_proxy(to: str, subject: str, body: str, proxy: dict) -> bool:
    """POST 到国内发信代理 (mailproxy)。任何失败 (网络/401/502) 都返回 False, 不抛异常。"""
    try:
        resp = _get_http_client().post(
            proxy["url"],
            json={"to": to, "subject": subject, "body": body},
            headers={"X-Mail-Token": proxy["token"]},
        )
    except Exception as e:  # noqa: BLE001 — 网络/连接错误降级记录, 不向上抛
        logger.warning("代理发信网络错误 to=%s url=%s: %s", to, proxy["url"], e)
        return False
    if resp.status_code == 200:
        logger.info("代理发信成功 to=%s url=%s", to, proxy["url"])
        return True
    logger.warning(
        "代理发信失败 to=%s url=%s status=%s body=%s",
        to, proxy["url"], resp.status_code, resp.text[:200],
    )
    return False


def _send_via_smtp(to: str, subject: str, body: str) -> bool:
    """直连 SMTP 发信 (原逻辑; 未配置/失败返回 False, 不抛异常)。"""
    cfg = _smtp_config()
    if not cfg["host"] or not cfg["user"] or not cfg["password"] or not cfg["mail_from"]:
        logger.warning("mailer 未配置 (缺 SMTP_HOST/USER/PASS/MAIL_FROM), 跳过发送 email=%s", to)
        return False
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr(("vibedollar", cfg["mail_from"]))
    msg["To"] = to
    try:
        with _connect_smtp(cfg) as server:
            server.sendmail(cfg["mail_from"], [to], msg.as_string())
        logger.info("验证码邮件发送成功 email=%s", to)
        return True
    except Exception as e:  # noqa: BLE001 — 邮件失败只降级记录, 不向上抛死
        logger.warning("验证码邮件发送失败 email=%s: %s", to, e)
        return False


def send_mail(to: str, subject: str, body: str) -> bool:
    """通用发信: 配了 MAIL_PROXY_URL 走国内代理, 否则直连 SMTP。

    Args:
        to: 收件人邮箱
        subject: 邮件标题
        body: 邮件正文

    Returns:
        bool: True=发送成功; False=未配置/发送失败 (功能降级, 不抛异常)。
    """
    if not to or not subject or not body:
        logger.warning("send_mail 收到空 to/subject/body")
        return False
    proxy = _proxy_config()
    if proxy["url"]:
        return _send_via_proxy(to, subject, body, proxy)
    return _send_via_smtp(to, subject, body)


def send_verification_code(email: str, code: str, purpose: str = "register") -> bool:
    """发送 6 位注册验证码邮件。

    已配置 MAIL_PROXY_URL 时经国内发信代理发送; 否则直连 SMTP (原逻辑)。
    兼容性保证: 未配 MAIL_PROXY_URL 时行为与改造前完全一致。

    Args:
        email: 收件人邮箱
        code: 6 位数字验证码

    Returns:
        bool: True=发送成功; False=未配置/发送失败 (功能降级, 不抛异常)。
    """
    if not email or not code:
        logger.warning("send_verification_code 收到空 email/code")
        return False

    # 2026-09-2x (owner: "注册验证码、key、提醒邮件是中文的, 应该是英文的"):
    #   客户全部来自 Reddit (英文语境), 用户可见邮件统一改英文。
    #   purpose: register(注册) | recover(找回 key) —— 同一真源, 只有首句不同。
    _intro = ("Your vibedollar verification code is"
              if str(purpose or "register") != "recover"
              else "You asked to recover your vibedollar API key — your verification code is")
    subject = ("[vibedollar] Your verification code"
               if str(purpose or "register") != "recover"
               else "[vibedollar] API key recovery code")
    body = (
        f"{_intro}: {code}\n\n"
        f"It is valid for {VERIFICATION_CODE_TTL_MINUTES} minutes — please finish verifying soon.\n"
        f"If you did not request this, you can safely ignore this email.\n"
    )
    return send_mail(email, subject, body)


def send_api_key_email(email: str, api_key: str) -> bool:
    """发送验证成功后的 API key 通知邮件 (自助注册用户找回 key 的唯一通道)。

    与 send_verification_code 共用同一通道: 配了 MAIL_PROXY_URL 走国内发信代理,
    否则直连 SMTP。任何异常都不向上抛出, 返回 bool (False = 失败/未配置)。

    保密红线: 邮件只含用户可直接使用的 key + 使用入口 + 支持邮箱,
    不含任何方法细节 (不描述内部逻辑/数据来源, 仅到「需求发现数据服务」级别)。

    Args:
        email: 收件人邮箱 (已验证注册的归一化邮箱)
        api_key: 该邮箱对应的 vibedollar API key

    Returns:
        bool: True=发送成功; False=未配置/发送失败 (功能降级, 不抛异常)。
    """
    if not email or not api_key:
        logger.warning("send_api_key_email 收到空 email/api_key")
        return False

    subject = "Your vibedollar API key"
    body = (
        f"Your vibedollar API key is: {api_key}\n\n"
        f"Add it to your MCP client request headers to call the vibedollar demand-discovery service:\n"
        f"    Authorization: Bearer <api_key>\n\n"
        f"Open https://vibedollar.net/account.html to see your balance and quota.\n"
        f"Need help? Contact support@vibedollar.net.\n"
    )
    return send_mail(email, subject, body)


def send_lead_notification(email: str, product: str, n: int) -> bool:
    """候选积压通知邮件 — 单订阅版 (2026-08-20 用户定稿文案: 直接说结果不说机制)。

    2026-09-12: 调度侧已改为**每账号每天 1 封汇总** (见 send_lead_digest);
    本函数保留供单订阅场景/测试使用。

    触发: 订阅候选 ≥ 阈值 (调度侧判定, 本函数只发信)。
    文案红线: 只说「新客户正在等你」+ 行动指引 (领取/评分), 不含任何
    方法论/内部机制 (候选池/词表/调度)。

    Args:
        email: 收件人邮箱
        product: 订阅的产品描述
        n: 候选数量

    Returns:
        bool: True=发送成功; False=未配置/发送失败 (降级, 不抛异常)。
    """
    if not email or not product:
        logger.warning("send_lead_notification 收到空 email/product")
        return False
    subject = f"You have {n} new customers waiting in \"{product[:30]}\""
    body = (
        f"People who have the problem \"{product}\" solves are talking about it on Reddit now.\n"
        f"They are real potential customers, and they are fresh — the sooner you reach out,\n"
        f"the better your odds.\n\n"
        f"Ask your agent to call vibe_leads to claim this batch and score it:\n"
        f"- relevant -> counted as delivered, ready to reach out\n"
        f"- not relevant -> still makes future batches more accurate\n"
        f"Leads are billed once, on the first claim; scoring is free.\n\n"
        f"Open https://vibedollar.net/account.html or just tell your agent.\n"
        f"To stop these notifications, reply to this email.\n"
    )
    return send_mail(email, subject, body)


def send_lead_digest(email: str, items: list) -> bool:
    """候选积压汇总邮件 — **每账号每天 1 封** (2026-09-12 owner 定调)。

    原来每个订阅各发一封 (有 3 个订阅超阈值 = 每天 3 封), 改成把该账号当天
    达标的订阅汇总成一封, 减少打扰。

    Args:
        email: 收件人邮箱
        items: [(product, n), ...] — 该账号当天达标的订阅与候选数 (按 n 降序更佳)

    Returns:
        bool: True=发送成功; False=未配置/发送失败/参数为空 (降级, 不抛异常)。
    文案红线同 send_lead_notification (只说结果 + 行动指引, 不含内部机制)。
    """
    items = [(p, int(n or 0)) for p, n in (items or []) if p]
    if not email or not items:
        logger.warning("send_lead_digest 收到空 email/items")
        return False
    if len(items) == 1:
        return send_lead_notification(email, items[0][0], items[0][1])
    total = sum(n for _, n in items)
    subject = f"You have {total} new customers waiting across {len(items)} subscriptions"
    lines = "\n".join(f"- \"{p[:40]}\": {n} new customers" for p, n in items)
    body = (
        f"Your target customers are talking about their problems on Reddit — real potential\n"
        f"customers, and fresh ones. Today {len(items)} of your subscriptions picked up new leads:\n\n"
        f"{lines}\n\n"
        f"Ask your agent to call vibe_leads to claim these and score them:\n"
        f"- relevant -> counted as delivered, ready to reach out\n"
        f"- not relevant -> still makes future batches more accurate\n"
        f"Leads are billed once, on the first claim; scoring is free.\n\n"
        f"Open https://vibedollar.net/account.html or just tell your agent.\n"
        f"To stop these notifications, reply to this email.\n"
    )
    return send_mail(email, subject, body)
