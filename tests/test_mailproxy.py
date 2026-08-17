"""mailproxy 国内 VPS 发信代理端点测试 (需求 C-1)。

覆盖:
  - 无 token / 错 token → 401 (fail closed)
  - 正确 token + 合法请求 → 200 {"ok": true} (mock SMTP send_mail)
  - SMTP 发信失败 → 502 (可重试语义)
  - 非法 email → 400; subject/body 为空 / 缺字段 → 400
  - /healthz → 200
  - send_mail 真实 SMTP 组装回归 (mock _connect_smtp, 断言 sendmail 调用)
  - send_mail 未配置 SMTP → False
"""

from __future__ import annotations

import sys
from email import message_from_string
from email.header import decode_header
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# mailproxy 目录 (mailproxy.py 所在, 无 __init__.py 的绝对导入约定)
MAILPROXY_DIR = Path(__file__).resolve().parents[1] / "mailproxy"
if str(MAILPROXY_DIR) not in sys.path:
    sys.path.insert(0, str(MAILPROXY_DIR))

import mailproxy  # noqa: E402

TOKEN = "test-mail-proxy-token"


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



@pytest.fixture(autouse=True)
def _env(monkeypatch):
    """每个用例重置相关环境变量 (token/SMTP 配置), 避免污染。"""
    for name in (
        "MAIL_PROXY_TOKEN",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASS",
        "MAIL_FROM",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)
    monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "sender@qq.com")
    monkeypatch.setenv("SMTP_PASS", "qq-smtp-auth-code")
    monkeypatch.setenv("MAIL_FROM", "sender@qq.com")


@pytest.fixture
def client() -> TestClient:
    """mailproxy FastAPI 应用 TestClient。"""
    return TestClient(mailproxy.app)


def _post(client, *, token=TOKEN, payload=None, headers=None):
    """POST /api/mail/send, token=None 表示不带鉴权头。"""
    h = dict(headers or {})
    if token is not None:
        h["X-Mail-Token"] = token
    return client.post("/api/mail/send", json=payload or {}, headers=h)


def _valid_payload() -> dict:
    return {"to": "user@qq.com", "subject": "注册验证码", "body": "你的验证码是 123456"}


def test_no_token_401(client):
    """缺 X-Mail-Token → 401。"""
    resp = _post(client, token=None, payload=_valid_payload())
    assert resp.status_code == 401
    assert resp.json()["ok"] is False


def test_wrong_token_401(client):
    """错 token → 401。"""
    resp = _post(client, token="wrong-token", payload=_valid_payload())
    assert resp.status_code == 401
    assert resp.json()["ok"] is False


def test_unconfigured_token_401(client, monkeypatch):
    """服务未配置 MAIL_PROXY_TOKEN → 一律 401 (fail closed)。"""
    monkeypatch.delenv("MAIL_PROXY_TOKEN", raising=False)
    resp = _post(client, token=TOKEN, payload=_valid_payload())
    assert resp.status_code == 401
    assert resp.json()["ok"] is False


def test_valid_request_200(client, monkeypatch):
    """正确 token + 合法请求 → 200 {"ok": true} (mock SMTP)。"""
    called: dict = {}
    monkeypatch.setattr(
        mailproxy, "send_mail",
        lambda to, subject, body: called.update(to=to, subject=subject, body=body) or True,
    )
    resp = _post(client, payload=_valid_payload())
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert called["to"] == "user@qq.com"
    assert called["subject"] == "注册验证码"


def test_smtp_failure_502(client, monkeypatch):
    """SMTP 发信失败 → 502 (可重试语义)。"""
    monkeypatch.setattr(mailproxy, "send_mail", lambda to, subject, body: False)
    resp = _post(client, payload=_valid_payload())
    assert resp.status_code == 502
    assert resp.json() == {"ok": False, "error": "smtp send failed"}


def test_invalid_email_400(client):
    """非法 email → 400。"""
    resp = _post(client, payload={"to": "not-an-email", "subject": "s", "body": "b"})
    assert resp.status_code == 400
    assert resp.json()["ok"] is False


@pytest.mark.parametrize(
    "payload",
    [
        {"to": "user@qq.com", "subject": "", "body": "b"},          # subject 空
        {"to": "user@qq.com", "subject": "s", "body": ""},          # body 空
        {"to": "user@qq.com"},                                      # 缺 subject/body
        {"subject": "s", "body": "b"},                              # 缺 to
        {},                                                         # 全缺
    ],
)
def test_empty_or_missing_fields_400(client, payload):
    """subject/body 为空或字段缺失 → 400。"""
    resp = _post(client, payload=payload)
    assert resp.status_code == 400
    assert resp.json()["ok"] is False


def test_healthz(client):
    """健康检查 → 200。"""
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_send_mail_real_smtp_assembly(monkeypatch):
    """send_mail 真实逻辑: mock _connect_smtp, 断言 sendmail 调用 (SMTP 组装回归)。"""
    sent: list = []

    class FakeServer:
        def sendmail(self, from_addr, to_addrs, msg):  # noqa: ANN001
            sent.append((from_addr, to_addrs, msg))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(mailproxy, "_connect_smtp", lambda cfg: FakeServer())
    assert mailproxy.send_mail("user@qq.com", "主题", "正文内容") is True
    from_addr, to_addrs, msg = sent[0]
    assert from_addr == "sender@qq.com"
    assert to_addrs == ["user@qq.com"]
    # 主题在 MIME Subject 头, 正文在解码后的 payload
    parsed = message_from_string(msg)
    assert "主题" in _decoded_header(parsed["Subject"])
    decoded = _decoded_text(msg)
    assert "正文内容" in decoded


def test_send_mail_not_configured(monkeypatch):
    """未配置 SMTP → send_mail 返回 False (降级不抛)。"""
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASS", raising=False)
    assert mailproxy.send_mail("user@qq.com", "s", "b") is False
