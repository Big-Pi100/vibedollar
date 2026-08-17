"""mailer.py 国内发信代理模式改造测试 (需求 C-2, 生产故障: QQ 邮箱拒绝境外 IP)。

改造: mailer.py 新增代理模式:
  - 配置 MAIL_PROXY_URL + MAIL_PROXY_TOKEN → POST 到国内 VPS 发信代理 (mailproxy)
  - 未配置 MAIL_PROXY_URL → 直连 SMTP (原逻辑, 行为不变)
  - 代理失败 (网络/401/502) → 返回 False (降级, 不抛)

覆盖:
  - 代理模式: MockTransport 断言请求 method/path/鉴权 header/JSON body
  - 代理 401/502 → send_verification_code 返回 False
  - 代理网络异常 → 返回 False
  - send_mail 通用入口同样走代理 (subject/body 原样透传)
  - 未配置 MAIL_PROXY_URL → 直连 SMTP (mock _connect_smtp, 原逻辑回归)
  - MAIL_PROXY_URL 配成空串 → 直连 SMTP (与未配置等价)
  - 未配置代理且未配置 SMTP → 返回 False (原降级行为)
  - send_mail 空参数 → False
"""

from __future__ import annotations

import json
import sys
from email import message_from_string
from email.header import decode_header
from pathlib import Path

import httpx
import pytest

# 项目根目录 (mailer.py 所在)
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mailer  # noqa: E402

PROXY_URL = "https://pay.keyievolution.fun/api/mail/send"
PROXY_TOKEN = "test-mail-proxy-token"


def _decoded_text(raw_msg: str) -> str:
    """从 MIME 原文解出正文文本 (兼容 base64 编码的中文正文)。"""
    parsed = message_from_string(raw_msg)
    payload = parsed.get_payload(decode=True)
    if payload is None:
        return parsed.get_payload()
    return payload.decode("utf-8", errors="replace")


def _decoded_header(value: str) -> str:
    """解 RFC 2047 编码的 MIME 头 (如 Subject: =?utf-8?b?...?=)。"""
    out: list[str] = []
    for part, charset in decode_header(value):
        if isinstance(part, bytes):
            out.append(part.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out)



class FakeSMTP:
    """模拟 smtplib 服务器对象 (记录 sendmail 调用)。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, list[str], str]] = []

    def sendmail(self, from_addr: str, to_addrs: list[str], msg: str) -> None:
        self.sent.append((from_addr, to_addrs, msg))

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args) -> bool:
        return False


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """每个用例清空相关环境变量并重置代理客户端, 避免跨用例污染。"""
    for name in (
        "MAIL_PROXY_URL",
        "MAIL_PROXY_TOKEN",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASS",
        "MAIL_FROM",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mailer, "_proxy_http_client", None)


def _proxy_client(captured: dict, status_code: int = 200):
    """构造 MockTransport 客户端, 把真实请求捕获到 captured。"""

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["path"] = request.url.path
        captured["method"] = request.method
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        captured["body"] = json.loads(request.content.decode("utf-8"))
        if status_code == 401:
            return httpx.Response(401, json={"ok": False, "error": "unauthorized"})
        if status_code == 502:
            return httpx.Response(502, json={"ok": False, "error": "smtp send failed"})
        return httpx.Response(200, json={"ok": True})

    return httpx.Client(transport=httpx.MockTransport(_handler))


def _enable_proxy(monkeypatch, status_code: int = 200) -> dict:
    """配 MAIL_PROXY_URL/TOKEN + 注入 MockTransport 客户端, 返回 captured。"""
    captured: dict = {}
    monkeypatch.setattr(mailer, "_get_http_client", lambda: _proxy_client(captured, status_code))
    monkeypatch.setenv("MAIL_PROXY_URL", PROXY_URL)
    monkeypatch.setenv("MAIL_PROXY_TOKEN", PROXY_TOKEN)
    return captured


def test_proxy_mode_sends_via_proxy(monkeypatch):
    """配置 MAIL_PROXY_URL → 走代理: MockTransport 断言路径/鉴权头/JSON body。"""
    captured = _enable_proxy(monkeypatch)

    assert mailer.send_verification_code("user@qq.com", "123456") is True

    assert captured["method"] == "POST"
    assert captured["path"] == "/api/mail/send"
    assert captured["url"].startswith(PROXY_URL)
    assert captured["headers"].get("x-mail-token") == PROXY_TOKEN
    assert captured["body"]["to"] == "user@qq.com"
    assert "vibedollar" in captured["body"]["subject"]
    assert "123456" in captured["body"]["body"]


def test_proxy_mode_502_returns_false(monkeypatch):
    """代理返回 502 (可重试语义) → 返回 False 降级。"""
    captured = _enable_proxy(monkeypatch, status_code=502)
    assert mailer.send_verification_code("user@qq.com", "123456") is False
    assert captured["path"] == "/api/mail/send"


def test_proxy_mode_401_returns_false(monkeypatch):
    """代理鉴权失败 (401) → 返回 False 降级。"""
    captured = _enable_proxy(monkeypatch, status_code=401)
    assert mailer.send_verification_code("user@qq.com", "123456") is False
    assert captured["path"] == "/api/mail/send"


def test_proxy_mode_network_error_returns_false(monkeypatch):
    """代理网络异常 (连接失败) → 返回 False 降级不抛。"""

    def _raise_handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        raise httpx.ConnectError("connection refused")

    client = httpx.Client(transport=httpx.MockTransport(_raise_handler))
    monkeypatch.setattr(mailer, "_get_http_client", lambda: client)
    monkeypatch.setenv("MAIL_PROXY_URL", PROXY_URL)
    monkeypatch.setenv("MAIL_PROXY_TOKEN", PROXY_TOKEN)

    assert mailer.send_verification_code("user@qq.com", "123456") is False


def test_send_mail_generic_proxy(monkeypatch):
    """通用 send_mail 同样走代理 (subject/body 原样透传)。"""
    captured = _enable_proxy(monkeypatch)

    assert mailer.send_mail("a@b.com", "主题", "正文内容") is True
    assert captured["body"] == {"to": "a@b.com", "subject": "主题", "body": "正文内容"}


def test_no_proxy_falls_back_to_direct_smtp(monkeypatch):
    """未配置 MAIL_PROXY_URL → 直连 SMTP (原逻辑回归)。"""
    fake = FakeSMTP()
    monkeypatch.setattr(mailer, "_connect_smtp", lambda cfg: fake)
    monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "sender@qq.com")
    monkeypatch.setenv("SMTP_PASS", "qq-smtp-auth-code")
    monkeypatch.setenv("MAIL_FROM", "sender@qq.com")

    assert mailer.send_verification_code("user@qq.com", "123456") is True
    assert len(fake.sent) == 1
    from_addr, to_addrs, msg = fake.sent[0]
    assert from_addr == "sender@qq.com"
    assert to_addrs == ["user@qq.com"]
    decoded = _decoded_text(msg)
    assert "123456" in decoded
    assert "vibedollar" in decoded
    # 主题在 MIME Subject 头 (非正文)
    parsed = message_from_string(msg)
    assert "[vibedollar]" in _decoded_header(parsed["Subject"])


def test_proxy_url_empty_string_uses_direct(monkeypatch):
    """MAIL_PROXY_URL 配成空串 → 直连 SMTP (与未配置等价)。"""
    fake = FakeSMTP()
    monkeypatch.setattr(mailer, "_connect_smtp", lambda cfg: fake)
    monkeypatch.setenv("MAIL_PROXY_URL", "")
    monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
    monkeypatch.setenv("SMTP_USER", "sender@qq.com")
    monkeypatch.setenv("SMTP_PASS", "qq-smtp-auth-code")
    monkeypatch.setenv("MAIL_FROM", "sender@qq.com")

    assert mailer.send_verification_code("user@qq.com", "123456") is True
    assert len(fake.sent) == 1


def test_no_proxy_no_smtp_config_returns_false(monkeypatch):
    """未配置代理且未配置 SMTP → 返回 False (原降级行为)。"""
    assert mailer.send_verification_code("user@qq.com", "123456") is False


def test_send_mail_empty_args(monkeypatch):
    """send_mail 空参数 → False。"""
    assert mailer.send_mail("", "subject", "body") is False
    assert mailer.send_mail("a@b.com", "", "body") is False
    assert mailer.send_mail("a@b.com", "subject", "") is False


# ── send_api_key_email (方案 A: 验证成功后的 API key 通知) ─────────


def test_api_key_email_via_proxy(monkeypatch):
    """send_api_key_email 走代理: 主题/正文含 key + 使用入口, 不含方法细节。"""
    captured = _enable_proxy(monkeypatch)

    assert mailer.send_api_key_email("user@qq.com", "vibedollar_testkey123") is True

    assert captured["body"]["to"] == "user@qq.com"
    assert "API key" in captured["body"]["subject"]
    body = captured["body"]["body"]
    assert "vibedollar_testkey123" in body
    assert "Authorization: Bearer" in body
    assert "vibedollar.net/account.html" in body
    assert "support@vibedollar.net" in body
    # 保密红线: 不出现内部方法细节 (验证码/数据库/pipeline 等)
    for forbidden in ("验证码", "vibe_verify", "sqlite", "pipeline"):
        assert forbidden not in body


def test_api_key_email_direct_smtp(monkeypatch):
    """未配置代理 → 直连 SMTP (与 send_verification_code 同通道)。"""
    fake = FakeSMTP()
    monkeypatch.setattr(mailer, "_connect_smtp", lambda cfg: fake)
    monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "sender@qq.com")
    monkeypatch.setenv("SMTP_PASS", "qq-smtp-auth-code")
    monkeypatch.setenv("MAIL_FROM", "sender@qq.com")

    assert mailer.send_api_key_email("user@qq.com", "vibedollar_testkey123") is True
    assert len(fake.sent) == 1
    _from_addr, to_addrs, msg = fake.sent[0]
    assert to_addrs == ["user@qq.com"]
    decoded = _decoded_text(msg)
    assert "vibedollar_testkey123" in decoded
    assert "Authorization: Bearer" in decoded
    parsed = message_from_string(msg)
    assert "API key" in _decoded_header(parsed["Subject"])


def test_api_key_email_empty_args(monkeypatch):
    """send_api_key_email 空参数 → False。"""
    assert mailer.send_api_key_email("", "key") is False
    assert mailer.send_api_key_email("a@b.com", "") is False


def test_api_key_email_unconfigured_returns_false(monkeypatch):
    """未配置代理且未配置 SMTP → 返回 False (功能降级, 不抛异常)。"""
    assert mailer.send_api_key_email("a@b.com", "vibedollar_key") is False
