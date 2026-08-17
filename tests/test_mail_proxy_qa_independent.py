"""QA 独立补测 — 国内 VPS 发信代理 (mailproxy + mailer 代理模式) 关键路径。

与工程师已有 test_mailproxy.py / test_mailer_proxy.py 互补, 侧重:
  - 鉴权 fail-closed 的"优先级"语义 (401 先于 400, 不泄露校验信息)
  - 邮箱校验边界 (宽松正则的接受/拒绝集合)
  - mailer 代理模式完整 URL / header / body 精确断言
  - 代理 401/502/网络错误 → False 不抛 (含 ReadTimeout / ConnectError)
  - MAIL_PROXY_URL 配了但 TOKEN 空 → 仍 POST 带空 token, 代理 401 → False 不裸奔
  - 回退路径: 未配置 MAIL_PROXY_URL → 直连 SMTP 原逻辑回归 (含 MIME 组装)
  - 空参数/纯空白 subject/body → False / 400

全部走 MockTransport / monkeypatch, 零真实网络。
"""

from __future__ import annotations

import json
import sys
from email import message_from_string
from email.header import decode_header
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAILPROXY_DIR = ROOT / "mailproxy"
if str(MAILPROXY_DIR) not in sys.path:
    sys.path.insert(0, str(MAILPROXY_DIR))

import mailer  # noqa: E402
import mailproxy  # noqa: E402

TOKEN = "qa-independent-token-abc123"

ENV_KEYS = (
    "MAIL_PROXY_URL",
    "MAIL_PROXY_TOKEN",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USER",
    "SMTP_PASS",
    "MAIL_FROM",
)


# ── 工具 ────────────────────────────────────────────────────


def _decoded_text(raw_msg: str) -> str:
    parsed = message_from_string(raw_msg)
    payload = parsed.get_payload(decode=True)
    if payload is None:
        return parsed.get_payload()
    return payload.decode("utf-8", errors="replace")


def _decoded_header(value: str) -> str:
    out: list[str] = []
    for part, charset in decode_header(value):
        if isinstance(part, bytes):
            out.append(part.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out)


class FakeSMTP:
    """记录 sendmail 调用的假 SMTP 服务器。"""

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
    """每个用例清空相关环境变量并重置 mailer 代理客户端。"""
    for name in ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mailer, "_proxy_http_client", None)


def _capture_client(captured: dict, status_code: int = 200):
    """MockTransport 客户端: 捕获完整请求到 captured。"""

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["path"] = request.url.path
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(status_code, json={"ok": status_code == 200})

    return httpx.Client(transport=httpx.MockTransport(_handler))


def _use_mock_transport(monkeypatch, captured: dict, status_code: int = 200) -> None:
    """注入 MockTransport 客户端 (不发真实网络)。"""
    monkeypatch.setattr(
        mailer, "_get_http_client", lambda: _capture_client(captured, status_code)
    )


# ══ 一、代理端鉴权 fail-closed ═════════════════════════════


@pytest.fixture
def proxy_client() -> TestClient:
    return TestClient(mailproxy.app)


@pytest.fixture
def _proxy_env(monkeypatch):
    """代理端正常环境 (token + SMTP 齐备), send_mail 由各用例自行 mock。"""
    monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)
    monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "noreply@qq.com")
    monkeypatch.setenv("SMTP_PASS", "auth-code")
    monkeypatch.setenv("MAIL_FROM", "noreply@qq.com")


def _post(client: TestClient, *, token=None, payload=None, headers=None):
    h = dict(headers or {})
    if token is not None:
        h["X-Mail-Token"] = token
    return client.post("/api/mail/send", json=payload or {}, headers=h)


def _ok_payload() -> dict:
    return {"to": "user@qq.com", "subject": "s", "body": "b"}


class TestProxyAuthFailClosed:
    """鉴权 fail-closed: 无/错/未配置 token 一律 401, 且先于参数校验。"""

    def test_no_token_401(self, proxy_client, _proxy_env, monkeypatch):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=None, payload=_ok_payload())
        assert resp.status_code == 401
        assert resp.json() == {"ok": False, "error": "unauthorized"}

    def test_wrong_token_401(self, proxy_client, _proxy_env, monkeypatch):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token="wrong", payload=_ok_payload())
        assert resp.status_code == 401

    def test_unconfigured_token_401_even_with_header(
        self, proxy_client, _proxy_env, monkeypatch
    ):
        """服务端未配 MAIL_PROXY_TOKEN → 带 token 也 401 (fail closed, 不裸奔)。"""
        monkeypatch.delenv("MAIL_PROXY_TOKEN", raising=False)
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload=_ok_payload())
        assert resp.status_code == 401

    def test_auth_checked_before_validation(self, proxy_client, _proxy_env, monkeypatch):
        """无 token + 非法 email → 401 (不是 400): 鉴权优先级最高, 不泄露校验信息。"""
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=None, payload={"to": "bad", "subject": "s", "body": "b"})
        assert resp.status_code == 401

    def test_wrong_token_invalid_email_401(self, proxy_client, _proxy_env, monkeypatch):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token="nope", payload={"to": "bad", "subject": "s", "body": "b"})
        assert resp.status_code == 401

    def test_correct_token_valid_payload_200_control(
        self, proxy_client, _proxy_env, monkeypatch
    ):
        """对照: 正确 token + 合法请求 → 200 (证明不是全 401)。"""
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload=_ok_payload())
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}


# ══ 二、邮箱校验与 502/400 语义 ════════════════════════════


class TestProxyValidation:
    """邮箱宽松正则的接受/拒绝集合 + 502 语义。"""

    @pytest.mark.parametrize(
        "bad_email",
        [
            "not-an-email",        # 无 @
            "a@b",                 # 无点域名
            "a b@c.com",           # 空格
            "@qq.com",             # 无本地部分
            "a@@b.com",            # 双 @
        ],
    )
    def test_invalid_email_400(self, proxy_client, _proxy_env, monkeypatch, bad_email):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload={"to": bad_email, "subject": "s", "body": "b"})
        assert resp.status_code == 400
        assert resp.json()["ok"] is False

    @pytest.mark.parametrize(
        "loose_email",
        [
            "a@b..com",          # 空域名段: 宽松正则按设计接受 (防明显非法输入, 非 RFC 严格)
            "  user@qq.com  ",   # 前后空白: 端点 strip 后校验, 按设计接受
            "user@qq.com ",      # 尾部单空格: strip 后接受
        ],
    )
    def test_loose_validation_accepted(self, proxy_client, _proxy_env, monkeypatch, loose_email):
        """宽松校验语义: 非明显非法输入被接受 (与 mcp_server.EMAIL_RE 一致)。"""
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload={"to": loose_email, "subject": "s", "body": "b"})
        assert resp.status_code == 200

    @pytest.mark.parametrize(
        "good_email",
        ["user@qq.com", "a@b.cn", "name.last+tag@sub.example.com"],
    )
    def test_valid_email_accepted(self, proxy_client, _proxy_env, monkeypatch, good_email):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload={"to": good_email, "subject": "s", "body": "b"})
        assert resp.status_code == 200

    @pytest.mark.parametrize(
        "payload",
        [
            {"to": "user@qq.com", "subject": "   ", "body": "b"},   # subject 纯空白
            {"to": "user@qq.com", "subject": "s", "body": "  \n "},  # body 纯空白
        ],
    )
    def test_whitespace_only_fields_400(self, proxy_client, _proxy_env, monkeypatch, payload):
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: True)
        resp = _post(proxy_client, token=TOKEN, payload=payload)
        assert resp.status_code == 400

    def test_smtp_failure_502(self, proxy_client, _proxy_env, monkeypatch):
        """SMTP 发信失败 → 502 (可重试语义), 不抛 500。"""
        monkeypatch.setattr(mailproxy, "send_mail", lambda to, s, b: False)
        resp = _post(proxy_client, token=TOKEN, payload=_ok_payload())
        assert resp.status_code == 502
        assert resp.json() == {"ok": False, "error": "smtp send failed"}

    def test_unconfigured_smtp_502(self, proxy_client, _proxy_env, monkeypatch):
        """代理端未配 SMTP → send_mail False → 端点 502 (不 500, 可重试)。"""
        for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "MAIL_FROM"):
            monkeypatch.delenv(name, raising=False)
        resp = _post(proxy_client, token=TOKEN, payload=_ok_payload())
        assert resp.status_code == 502

    def test_healthz_no_auth_needed(self, proxy_client, _proxy_env):
        resp = proxy_client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}


# ══ 三、mailer 代理模式 (境外侧) ════════════════════════════


class TestMailerProxyMode:
    """MockTransport 断言: 完整 URL / header / body / 失败降级不抛。"""

    def test_posts_to_proxy_endpoint(self, monkeypatch):
        captured: dict = {}
        _use_mock_transport(monkeypatch, captured)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://pay.keyievolution.fun/api/mail/send")
        monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)

        assert mailer.send_mail("user@qq.com", "主题", "正文") is True

        assert captured["method"] == "POST"
        assert captured["url"] == "https://pay.keyievolution.fun/api/mail/send"
        assert captured["path"] == "/api/mail/send"
        assert captured["headers"].get("x-mail-token") == TOKEN
        body = json.loads(captured["body"])
        assert body == {"to": "user@qq.com", "subject": "主题", "body": "正文"}

    def test_token_header_present_and_exact(self, monkeypatch):
        captured: dict = {}
        _use_mock_transport(monkeypatch, captured)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://proxy.example/api/mail/send")
        monkeypatch.setenv("MAIL_PROXY_TOKEN", "  spaced-token  ")  # 前后空格应被 strip

        assert mailer.send_mail("u@qq.com", "s", "b") is True
        assert captured["headers"].get("x-mail-token") == "spaced-token"

    def test_proxy_url_with_trailing_slash(self, monkeypatch):
        """URL 带尾斜杠 → 直接 POST 到该 URL, path 保持原样 (不额外拼接)。"""
        captured: dict = {}
        _use_mock_transport(monkeypatch, captured)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://proxy.example/api/mail/send/")
        monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)

        assert mailer.send_mail("u@qq.com", "s", "b") is True
        assert captured["url"] == "https://proxy.example/api/mail/send/"
        assert captured["path"] == "/api/mail/send/"

    @pytest.mark.parametrize("status_code", [401, 403, 500, 502, 503])
    def test_non_200_status_returns_false(self, monkeypatch, status_code):
        """代理任意非 200 → False (降级不抛)。"""
        captured: dict = {}
        _use_mock_transport(monkeypatch, captured, status_code=status_code)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://proxy.example/api/mail/send")
        monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)
        assert mailer.send_mail("u@qq.com", "s", "b") is False

    @pytest.mark.parametrize(
        "exc",
        [
            httpx.ConnectError("connection refused"),
            httpx.ReadTimeout("timed out"),
            httpx.ConnectTimeout("connect timed out"),
        ],
    )
    def test_network_errors_return_false(self, monkeypatch, exc):
        """代理网络错误 (Connect/Read/Timeout) → False 不抛。"""

        def _raise_handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
            raise exc

        client = httpx.Client(transport=httpx.MockTransport(_raise_handler))
        monkeypatch.setattr(mailer, "_get_http_client", lambda: client)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://proxy.example/api/mail/send")
        monkeypatch.setenv("MAIL_PROXY_TOKEN", TOKEN)
        assert mailer.send_mail("u@qq.com", "s", "b") is False

    def test_proxy_url_set_token_empty_still_posts_and_degrades(self, monkeypatch):
        """MAIL_PROXY_URL 配了但 TOKEN 空 → 仍 POST (带空 token), 代理 401 → False 不裸奔。"""
        captured: dict = {}
        _use_mock_transport(monkeypatch, captured, status_code=401)
        monkeypatch.setenv("MAIL_PROXY_URL", "https://proxy.example/api/mail/send")
        monkeypatch.delenv("MAIL_PROXY_TOKEN", raising=False)

        assert mailer.send_mail("u@qq.com", "s", "b") is False
        # 请求确实发出 (不会因缺 token 本地抛错), 空 token 头仍携带
        assert captured["path"] == "/api/mail/send"
        assert captured["headers"].get("x-mail-token") == ""

    def test_send_mail_empty_args_false(self, monkeypatch):
        assert mailer.send_mail("", "s", "b") is False
        assert mailer.send_mail("u@qq.com", "", "b") is False
        assert mailer.send_mail("u@qq.com", "s", "") is False


# ══ 四、回退路径: 未配 MAIL_PROXY_URL → 直连 SMTP ══════════


class TestMailerFallbackDirectSmtp:
    """未配置代理 → 直连 SMTP 原逻辑回归。"""

    def _enable_direct(self, monkeypatch) -> FakeSMTP:
        fake = FakeSMTP()
        monkeypatch.setattr(mailer, "_connect_smtp", lambda cfg: fake)
        monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.setenv("SMTP_USER", "noreply@qq.com")
        monkeypatch.setenv("SMTP_PASS", "auth-code")
        monkeypatch.setenv("MAIL_FROM", "noreply@qq.com")
        return fake

    def test_direct_smtp_without_proxy(self, monkeypatch):
        """未配 MAIL_PROXY_URL → 直连 SMTP (send_verification_code)。"""
        fake = self._enable_direct(monkeypatch)
        assert mailer.send_verification_code("user@qq.com", "654321") is True
        assert len(fake.sent) == 1
        from_addr, to_addrs, msg = fake.sent[0]
        assert from_addr == "noreply@qq.com"
        assert to_addrs == ["user@qq.com"]
        assert "654321" in _decoded_text(msg)
        parsed = message_from_string(msg)
        assert "[vibedollar]" in _decoded_header(parsed["Subject"])

    def test_proxy_url_absent_vs_empty_equivalent(self, monkeypatch):
        """未配与配空串等价 → 均直连 SMTP。"""
        for val in (None, "", "   "):
            monkeypatch.setenv("MAIL_PROXY_URL", val or "")
            fake = self._enable_direct(monkeypatch)
            assert mailer.send_mail("u@qq.com", "s", "b") is True
            assert len(fake.sent) == 1

    def test_direct_smtp_mime_assembly_unicode(self, monkeypatch):
        """直连模式 MIME 组装: 中文主题/正文正确编码 (回归原逻辑)。"""
        fake = self._enable_direct(monkeypatch)
        assert mailer.send_mail("user@qq.com", "中文主题", "中文正文内容") is True
        from_addr, to_addrs, msg = fake.sent[0]
        assert to_addrs == ["user@qq.com"]
        parsed = message_from_string(msg)
        assert "中文主题" in _decoded_header(parsed["Subject"])
        assert "中文正文内容" in _decoded_text(msg)

    def test_no_proxy_no_smtp_returns_false(self, monkeypatch):
        """未配代理且未配 SMTP → False (降级不抛)。"""
        assert mailer.send_verification_code("user@qq.com", "123456") is False

    def test_smtp_failure_returns_false(self, monkeypatch):
        """直连 SMTP 抛异常 → False 不抛。"""

        def _boom(cfg):  # noqa: ARG001
            raise smtplib.SMTPAuthenticationError(535, b"auth failed")

        import smtplib

        monkeypatch.setattr(mailer, "_connect_smtp", _boom)
        monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
        monkeypatch.setenv("SMTP_USER", "noreply@qq.com")
        monkeypatch.setenv("SMTP_PASS", "bad")
        monkeypatch.setenv("MAIL_FROM", "noreply@qq.com")
        assert mailer.send_mail("u@qq.com", "s", "b") is False

    def test_smtp_missing_config_returns_false(self, monkeypatch):
        """缺 SMTP_USER → False (不尝试连接)。"""
        monkeypatch.setenv("SMTP_HOST", "smtp.qq.com")
        monkeypatch.setenv("SMTP_PASS", "auth-code")
        assert mailer.send_mail("u@qq.com", "s", "b") is False
