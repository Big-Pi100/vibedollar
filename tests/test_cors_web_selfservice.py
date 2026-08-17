"""T05: 网页自助链路 CORS 安全测试 + 前端 api_key 不泄漏静态断言。

覆盖 (设计文档 §2 CORS 方案 / §7 安全注意事项):
  1. payment/app.py:  合法 Origin preflight 返回 ACAO; 恶意 Origin 不返回; allow_credentials=False
  2. creem_payment/app.py: 同上
  3. mcp_server.py:  fastmcp http_app + CORSMiddleware 等价行为 (恶意 Origin preflight 无 ACAO);
     源码断言: --cors-origins 解析 / 不传走原路径 (agent 链路零回归) / 无通配符白名单
  4. 前端静态断言: api_key 只 sessionStorage / 不落 localStorage/URL/日志 / Creem 走 POST body /
     no-referrer / 无 eval 注入

运行: python -m pytest tests/test_cors_web_selfservice.py -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Ensure project root is on sys.path so `mcp_server` / `creem_payment` are importable
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# payment/ 为无包目录 (绝对导入约定), 需单独插入路径
PAYMENT_DIR = PROJECT_ROOT / "payment"
if str(PAYMENT_DIR) not in sys.path:
    sys.path.insert(0, str(PAYMENT_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.middleware import Middleware  # noqa: E402
from starlette.middleware.cors import CORSMiddleware  # noqa: E402

GOOD_ORIGIN = "https://vibedollar.net"
EVIL_ORIGIN = "https://evil.example"


def preflight_headers(origin: str) -> dict:
    return {
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }


# ── ① payment/app.py ────────────────────────────────────────────────
def test_payment_app_cors_good_origin():
    from app import app as payment_app

    with TestClient(payment_app) as client:
        r = client.options("/api/pay/native", headers=preflight_headers(GOOD_ORIGIN))
    assert r.status_code in (200, 204), f"preflight status: {r.status_code}"
    assert r.headers.get("access-control-allow-origin") == GOOD_ORIGIN
    # 无跨域 cookie 凭据
    assert "access-control-allow-credentials" not in r.headers


def test_payment_app_cors_evil_origin_no_acao():
    from app import app as payment_app

    with TestClient(payment_app) as client:
        r = client.options("/api/pay/native", headers=preflight_headers(EVIL_ORIGIN))
    # 恶意 Origin: 不允许, 不得返回 ACAO (核心安全契约——浏览器因缺少 ACAO 拒绝跨域读取)。
    # 注: Starlette 细节可能仍带 allow-methods/allow-headers 头, 但缺少 ACAO 时浏览器不放行,
    #     这些头无安全影响; 关键断言是 access-control-allow-origin 不存在。
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_payment_app_cors_no_wildcard_and_no_credentials():
    from app import app as payment_app

    mw = [m for m in payment_app.user_middleware]
    cors = [m for m in mw if m.cls.__name__ == "CORSMiddleware"]
    assert cors, "CORSMiddleware not registered on payment app"
    kw = cors[0].kwargs
    assert kw.get("allow_origins") == [GOOD_ORIGIN], "whitelist must be exact vibedollar.net"
    assert "*" not in kw.get("allow_origins", [])
    assert kw.get("allow_credentials") is False


# ── ② creem_payment/app.py ──────────────────────────────────────────
def test_creem_app_cors_good_origin():
    from creem_payment.app import app as creem_app

    with TestClient(creem_app) as client:
        r = client.options("/creem/checkout", headers=preflight_headers(GOOD_ORIGIN))
    assert r.status_code in (200, 204), f"preflight status: {r.status_code}"
    assert r.headers.get("access-control-allow-origin") == GOOD_ORIGIN
    assert "access-control-allow-credentials" not in r.headers


def test_creem_app_cors_evil_origin_no_acao():
    from creem_payment.app import app as creem_app

    with TestClient(creem_app) as client:
        r = client.options("/creem/checkout", headers=preflight_headers(EVIL_ORIGIN))
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_creem_app_cors_no_wildcard_and_no_credentials():
    from creem_payment.app import app as creem_app

    mw = [m for m in creem_app.user_middleware]
    cors = [m for m in mw if m.cls.__name__ == "CORSMiddleware"]
    assert cors, "CORSMiddleware not registered on creem app"
    kw = cors[0].kwargs
    assert kw.get("allow_origins") == [GOOD_ORIGIN]
    assert "*" not in kw.get("allow_origins", [])
    assert kw.get("allow_credentials") is False


# ── ③ mcp_server.py (fastmcp http_app + CORSMiddleware) ─────────────
def _build_mcp_cors_app(origins: list[str]):
    """等价于 mcp_server.py __main__ 里 --cors-origins 的构造逻辑。"""
    import mcp_server

    return mcp_server.mcp.http_app(
        middleware=[
            Middleware(
                CORSMiddleware,
                allow_origins=origins,
                allow_methods=["GET", "POST", "OPTIONS"],
                allow_headers=["*"],
                expose_headers=["mcp-session-id"],
                allow_credentials=False,
            )
        ]
    )


def test_mcp_cors_good_origin_preflight():
    app = _build_mcp_cors_app([GOOD_ORIGIN])
    with TestClient(app) as client:
        r = client.options("/mcp", headers=preflight_headers(GOOD_ORIGIN))
    assert r.status_code in (200, 204), f"preflight status: {r.status_code}"
    assert r.headers.get("access-control-allow-origin") == GOOD_ORIGIN
    assert "access-control-allow-credentials" not in r.headers


def test_mcp_cors_evil_origin_no_acao():
    app = _build_mcp_cors_app([GOOD_ORIGIN])
    with TestClient(app) as client:
        r = client.options("/mcp", headers=preflight_headers(EVIL_ORIGIN))
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_mcp_cors_origins_comma_parsing():
    """--cors-origins 逗号分隔 + strip 解析: 多个源都放行, 空格被清理。"""
    raw = "  https://vibedollar.net , http://localhost:8000  "
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    assert origins == ["https://vibedollar.net", "http://localhost:8000"]
    app = _build_mcp_cors_app(origins)
    with TestClient(app) as client:
        r = client.options("/mcp", headers=preflight_headers("http://localhost:8000"))
    assert r.status_code in (200, 204)
    assert r.headers.get("access-control-allow-origin") == "http://localhost:8000"


def test_mcp_server_source_cors_config():
    """源码断言: 不传 --cors-origins 走原路径 (agent 链路零回归); 无通配符; allow_credentials=False。"""
    src = (PROJECT_ROOT / "mcp_server.py").read_text(encoding="utf-8")
    # 参数与分支
    assert "--cors-origins" in src
    assert "if args.cors_origins.strip():" in src
    assert 'mcp.run(transport="http", host=args.host, port=args.port)' in src, "不传参数必须走原启动路径"
    assert "allow_credentials=False" in src
    # 不允许通配符白名单
    assert re.search(r"allow_origins\s*=\s*\[\s*['\"]\*['\"]\s*\]", src) is None
    # 不允许 allow_origins=["*"]
    assert 'allow_origins=["*"]' not in src
    assert "allow_origins = ['*']" not in src


# ── ④ 前端静态安全断言 ──────────────────────────────────────────────
ACCOUNT_JS = (PROJECT_ROOT / "site" / "js" / "account.js").read_text(encoding="utf-8")
MCP_CLIENT_JS = (PROJECT_ROOT / "site" / "js" / "mcp-client.js").read_text(encoding="utf-8")
ACCOUNT_HTML = (PROJECT_ROOT / "site" / "account.html").read_text(encoding="utf-8")
SUCCESS_HTML = (PROJECT_ROOT / "site" / "upgrade-success.html").read_text(encoding="utf-8")


def test_frontend_api_key_no_localstorage():
    # localStorage 只允许出现在注释说明里 (说明"不落 localStorage")
    code_lines = [
        ln for ln in ACCOUNT_JS.splitlines() if "localStorage" in ln and not ln.strip().startswith("*")
    ]
    assert not code_lines, f"account.js 不应使用 localStorage: {code_lines}"


def test_frontend_api_key_only_sessionstorage():
    # 明确断言 sessionStorage 是唯一的持久化读写点
    assert "sessionStorage.setItem" in ACCOUNT_JS
    assert "localStorage.setItem" not in ACCOUNT_JS
    assert "localStorage.getItem" not in ACCOUNT_JS


def test_frontend_no_key_in_url_or_console():
    # api_key 不进 URL 查询串
    assert re.search(r"URLSearchParams\([^)]*api_key", ACCOUNT_JS) is None
    assert "api_key=" not in ACCOUNT_JS
    # console 不打完整 key: console.* 只出现在错误日志且不含 state.apiKey
    for m in re.finditer(r"console\.\w+\(([^)]*)\)", ACCOUNT_JS):
        args = m.group(1)
        assert "apiKey" not in args and "api_key" not in args, f"console 可能泄漏 key: {args}"
    assert "console.log(state.apiKey" not in ACCOUNT_JS


def test_frontend_creem_posts_key_in_body():
    # Creem checkout 请求体包含 api_key (POST body, 非 URL)
    assert "api_key: state.apiKey" in ACCOUNT_JS
    assert "body: JSON.stringify(payload)" in ACCOUNT_JS
    # 不应把 key 拼进 URL
    assert re.search(r"CREEM_CHECKOUT_URL\s*\+\s*['\"][^'\"]*api_key", ACCOUNT_JS) is None
    assert "?api_key=" not in ACCOUNT_JS


def test_frontend_referrer_no_referrer():
    assert '<meta name="referrer" content="no-referrer">' in ACCOUNT_HTML
    assert '<meta name="referrer" content="no-referrer">' in SUCCESS_HTML


def test_frontend_no_eval_or_inline_injection():
    assert "eval(" not in ACCOUNT_JS
    assert "new Function" not in ACCOUNT_JS
    assert "document.write" not in ACCOUNT_JS
    assert "document.write" not in MCP_CLIENT_JS


def test_frontend_xss_escape_on_dynamic_html():
    # 所有插入动态数据的 innerHTML 必须经过 escHtml
    # 简化静态断言: renderBalance 内所有插值都用 escHtml, 不允许裸拼接 res.xxx
    for pat in ["' + res.tier + '", "' + res.status + '", "' + res.quota", "+ res."]:
        assert pat not in ACCOUNT_JS, f"动态数据未 escape: {pat}"
    # 明确工具函数存在且被使用
    assert "function escHtml" in ACCOUNT_JS
    assert "escHtml(tool)" in ACCOUNT_JS
