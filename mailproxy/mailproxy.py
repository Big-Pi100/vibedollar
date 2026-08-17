"""vibedollar 国内 VPS 发信代理 (解决 QQ 邮箱拒绝境外 IP 发信)。

生产故障 (已确认根因): 境外新加坡 MCP (43.160.214.151) 直连 smtp.qq.com 被风控
拒绝 (实测日志: `502 Invalid input from 43.160.214.151 to qq.com`)。
国内 VPS (111.230.197.4) 对 QQ SMTP 无风控, 故部署本轻量代理:
境外 mailer 调本端点, 由国内 IP 直连 smtp.qq.com 发信。

端点:
  POST /api/mail/send  鉴权头 X-Mail-Token → SMTP 发信
                       200 成功 / 400 校验失败 / 401 未授权 / 502 发信失败(可重试)
  GET  /healthz        健康检查 (nginx 探活)

鉴权: token 与 .env 的 MAIL_PROXY_TOKEN 恒时比较 (secrets.compare_digest);
     未配置 MAIL_PROXY_TOKEN 或请求缺 token → 一律 401 (fail closed)。

SMTP 配置从环境变量读取 (与境外 mailer.py 同一套变量名, 代码不含真实凭据):
  SMTP_HOST    SMTP 服务器地址 (必填; 未配置时发信返回 502)
  SMTP_PORT    SMTP 端口 (默认 465; 465=SSL, 587=STARTTLS, 其他按 STARTTLS 处理)
  SMTP_USER    SMTP 登录用户名 (必填)
  SMTP_PASS    SMTP 登录密码 (必填)
  MAIL_FROM    发件人地址 (可选, 默认 = SMTP_USER)

运行: uvicorn mailproxy:app --host 127.0.0.1 --port 8200
部署: 只监听本机, 由国内 VPS nginx (pay.keyievolution.fun 443) 反代 /api/mail/*。
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import smtplib
import ssl
from email.mime.text import MIMEText
from email.utils import formataddr

from dotenv import load_dotenv
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel

# 本文件所在目录 (mailproxy/), 用于加载同目录 .env
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 10  # SMTP 连接/收发超时, 防止发信卡死请求

# 注册邮箱格式 (宽松校验, 与 mcp_server.EMAIL_RE 一致, 防明显非法输入)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = FastAPI(title="vibedollar mail proxy", version="1.0.0")


class MailSendRequest(BaseModel):
    """POST /api/mail/send 请求体 (字段默认空串, 由端点手动校验返回 400)。"""

    to: str = ""
    subject: str = ""
    body: str = ""


def smtp_config() -> dict:
    """从环境变量读取 SMTP 配置 (不含真实凭据硬编码)。"""
    host = (os.getenv("SMTP_HOST") or "").strip()
    try:
        port = int(os.getenv("SMTP_PORT") or "465")
    except (TypeError, ValueError):
        port = 465
    user = (os.getenv("SMTP_USER") or "").strip()
    password = os.getenv("SMTP_PASS") or ""
    mail_from = (os.getenv("MAIL_FROM") or "").strip() or user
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


def send_mail(to: str, subject: str, body: str) -> bool:
    """通过 SMTP 发送一封文本邮件 (可被测试 monkeypatch 替换)。

    Args:
        to: 收件人邮箱
        subject: 邮件标题
        body: 邮件正文

    Returns:
        bool: True=发送成功; False=未配置/发送失败 (降级记录, 不抛异常)。
    """
    cfg = smtp_config()
    if not cfg["host"] or not cfg["user"] or not cfg["password"] or not cfg["mail_from"]:
        logger.warning("mailproxy 未配置 (缺 SMTP_HOST/USER/PASS/MAIL_FROM), 发信失败 to=%s", to)
        return False

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr(("vibedollar", cfg["mail_from"]))
    msg["To"] = to

    try:
        with _connect_smtp(cfg) as server:
            server.sendmail(cfg["mail_from"], [to], msg.as_string())
        logger.info("mailproxy SMTP 发信成功 to=%s", to)
        return True
    except Exception as e:  # noqa: BLE001 — 发信失败只降级记录, 返回 502 可重试
        logger.warning("mailproxy SMTP 发信失败 to=%s: %s", to, e)
        return False


def _authorized(x_mail_token: str | None) -> bool:
    """恒时比较 token; 未配置 MAIL_PROXY_TOKEN 或请求缺 token → False (fail closed)。"""
    expected = (os.getenv("MAIL_PROXY_TOKEN") or "").strip()
    if not expected or not x_mail_token:
        return False
    return secrets.compare_digest(x_mail_token.encode("utf-8"), expected.encode("utf-8"))


@app.get("/healthz")
def healthz() -> dict:
    """健康检查 (本机/nginx 探活)。"""
    return {"ok": True}


@app.post("/api/mail/send")
def api_mail_send(
    req: MailSendRequest,
    x_mail_token: str | None = Header(default=None, alias="X-Mail-Token"),
) -> JSONResponse:
    """发信代理端点。

    语义:
      401 鉴权失败 (缺/错 token, 或服务未配置 MAIL_PROXY_TOKEN)
      400 请求非法 (邮箱格式错误 / subject/body 为空)
      200 发信成功 {"ok": true}
      502 发信失败 {"ok": false, "error": ...} (可重试语义, 境外 mailer 降级返回 False)
    """
    if not _authorized(x_mail_token):
        return JSONResponse(status_code=401, content={"ok": False, "error": "unauthorized"})

    to = (req.to or "").strip()
    subject = (req.subject or "").strip()
    body = (req.body or "").strip()
    if not EMAIL_RE.match(to):
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid email"})
    if not subject or not body:
        return JSONResponse(status_code=400, content={"ok": False, "error": "subject and body are required"})

    ok = send_mail(to, subject, body)
    if not ok:
        return JSONResponse(status_code=502, content={"ok": False, "error": "smtp send failed"})
    return JSONResponse(status_code=200, content={"ok": True})
