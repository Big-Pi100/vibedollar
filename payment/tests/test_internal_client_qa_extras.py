"""QA 独立补测: InternalSetTierClient._normalize_base_url 边界验证 (BugFix Round 1)。

工程师新增 _normalize_base_url 修复生产 404 (/internal/internal/set_tier)。
payment/tests/test_internal_client.py 已覆盖主回归路径, 本文件补充其未覆盖边界:

  - 混合大小写 (iNtErNaL) 剥离
  - internal 在中间 (非末段) 保留 → 不误伤子路径
  - 三层双前缀 internal/Internal/internal 全部剥离
  - 裸 "internal" (无 scheme / 无前导斜杠) 不当作路径段, 保留
  - 多层路径下末段 internal 剥离、其余保留
  - 集成层 (MockTransport) 验证: 子路径 / foo_internal 场景真实请求 URL 正确

零网络: 全部使用 httpx.MockTransport 捕获请求 path。
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx

# payment 目录 (internal_client.py 所在, 与既有测试相同的绝对导入约定)
PAYMENT_DIR = Path(__file__).resolve().parents[1]
if str(PAYMENT_DIR) not in sys.path:
    sys.path.insert(0, str(PAYMENT_DIR))

from internal_client import InternalSetTierClient  # noqa: E402

BASE = "https://mcp.vibedollar.net"
EXPECTED_PATH = "/internal/set_tier"


# ── 单元层: _normalize_base_url ─────────────────────────────

def test_normalize_mixed_case_internal() -> None:
    """混合大小写 iNtErNaL 同样归一 (大小写不敏感剥离)。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(f"{BASE}/iNtErNaL") == BASE
    assert normalize(f"{BASE}/InTeRnAl/") == BASE


def test_normalize_internal_in_middle_preserved() -> None:
    """internal 在中间 (非末段) → 保留, 不误伤子路径。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(f"{BASE}/internal/api") == f"{BASE}/internal/api"
    assert normalize(f"{BASE}/api/internal/x") == f"{BASE}/api/internal/x"
    assert normalize(f"{BASE}/api/internal/api") == f"{BASE}/api/internal/api"


def test_normalize_multi_path_only_last_segment_stripped() -> None:
    """多层路径仅剥离末段 internal, 前面的 internal 段保留。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(f"{BASE}/a/internal/b/internal/") == f"{BASE}/a/internal/b"
    assert normalize(f"{BASE}/a/b/internal") == f"{BASE}/a/b"


def test_normalize_triple_internal() -> None:
    """三层双前缀 internal/Internal/iNtErNaL 全部剥离为根。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(f"{BASE}/internal/Internal/iNtErNaL/") == BASE


def test_normalize_bare_internal_word_preserved() -> None:
    """裸 internal (无 scheme / 无前导斜杠) 不构成路径段, 保留。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize("internal") == "internal"
    assert normalize("internal/") == "internal"


def test_normalize_empty_and_none_safe() -> None:
    """空串 / None 防御: 不抛异常, 返回空串 (后续拼接由调用方约定保证)。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize("") == ""
    assert normalize(None) == ""  # 类型注解为 str, 但实现防御 None


def test_normalize_foo_internal_preserved() -> None:
    """foo_internal 等非独立段不误伤 (与既有用例呼应, 单独断言)。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(f"{BASE}/foo_internal") == f"{BASE}/foo_internal"
    assert normalize(f"{BASE}/foo_internal/") == f"{BASE}/foo_internal"


# ── 集成层: MockTransport 捕获真实请求 URL ──────────────────


def _capture_path(base_url: str) -> str:
    """构造 MockTransport 客户端并返回真实请求的 url.path。"""
    captured: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        return httpx.Response(200, json={"ok": True, "tier": "starter"})

    client = InternalSetTierClient(
        base_url,
        "test-internal-token",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    import asyncio

    asyncio.run(client.set_tier("api_key_1", "starter", "VD1"))
    return captured["path"]


def test_request_path_internal_in_middle_preserved() -> None:
    """base_url 含子路径且 internal 在中间 → URL 保留子路径, 仅拼接一次 /internal。"""
    path = _capture_path(f"{BASE}/internal/api")
    assert path == "/internal/api/internal/set_tier"


def test_request_path_foo_internal_preserved() -> None:
    """base_url 末段 foo_internal → 不误伤, 正常拼接 /internal/set_tier。"""
    path = _capture_path(f"{BASE}/foo_internal")
    assert path == "/foo_internal/internal/set_tier"


def test_request_path_subpath_with_trailing_internal() -> None:
    """base_url 子路径末段为 internal → 剥离该末段, 其余子路径保留。"""
    path = _capture_path(f"{BASE}/api/internal/")
    assert path == "/api/internal/set_tier"


def test_request_path_upper_internal() -> None:
    """base_url 大写 INTERNAL → 归一后请求 /internal/set_tier。"""
    path = _capture_path(f"{BASE}/INTERNAL")
    assert path == EXPECTED_PATH


def test_request_path_triple_internal() -> None:
    """三层 internal 前缀 → 归一后仅一次 /internal/set_tier, 无重复。"""
    path = _capture_path(f"{BASE}/internal/Internal/iNtErNaL/")
    assert path == EXPECTED_PATH
