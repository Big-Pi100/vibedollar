"""InternalSetTierClient base_url 路径规范化回归测试 (生产 404: /internal 重复拼接)。

生产 Bug: .env 配置 VIBEDOLLAR_INTERNAL_BASE_URL=https://mcp.vibedollar.net/internal,
而 internal_client.py L52 又拼接 /internal/set_tier → 实际请求
https://mcp.vibedollar.net/internal/internal/set_tier → 境外返回 404 api_key not found。

本用例用 httpx.MockTransport 捕获真实请求路径, 断言三种 base_url 形态
(带 /internal、带 /internal/、不带路径) 均生成 .../internal/set_tier,
无重复 /internal、无尾斜杠问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

# payment 目录 (internal_client.py 所在, 无 __init__.py 的绝对导入约定)
PAYMENT_DIR = Path(__file__).resolve().parents[1]
if str(PAYMENT_DIR) not in sys.path:
    sys.path.insert(0, str(PAYMENT_DIR))

from internal_client import InternalSetTierClient  # noqa: E402

EXPECTED_PATH = "/internal/set_tier"
BASE = "https://mcp.vibedollar.net"


def _capture_client(base_url: str) -> tuple[InternalSetTierClient, dict]:
    """构造 MockTransport 客户端, 返回 (client, captured)。

    captured["path"] 记录真实请求路径 (request.url.path), 供断言。
    """
    captured: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        return httpx.Response(200, json={"ok": True, "tier": "starter"})

    client = InternalSetTierClient(
        base_url,
        "test-internal-token",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    return client, captured


async def test_base_url_with_internal_no_duplicate() -> None:
    """回归: base_url 带 /internal → 请求 /internal/set_tier (无重复前缀)。"""
    client, captured = _capture_client(f"{BASE}/internal")
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert result.status_code == 200
    assert captured["path"] == EXPECTED_PATH
    assert "/internal/internal" not in captured["path"]


async def test_base_url_with_internal_trailing_slash() -> None:
    """回归: base_url 带 /internal/ (尾斜杠) → 同样正确。"""
    client, captured = _capture_client(f"{BASE}/internal/")
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert captured["path"] == EXPECTED_PATH
    assert "/internal/internal" not in captured["path"]


async def test_base_url_without_path() -> None:
    """base_url 不带路径 → 请求 /internal/set_tier (原有行为不回归)。"""
    client, captured = _capture_client(BASE)
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert captured["path"] == EXPECTED_PATH


async def test_base_url_plain_trailing_slash() -> None:
    """base_url 仅带尾斜杠 → 同样正确。"""
    client, captured = _capture_client(f"{BASE}/")
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert captured["path"] == EXPECTED_PATH


async def test_base_url_case_insensitive_internal() -> None:
    """大小写不敏感: /Internal 同样归一, 不产生重复路径。"""
    client, captured = _capture_client(f"{BASE}/Internal/")
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert captured["path"] == EXPECTED_PATH


async def test_base_url_double_internal() -> None:
    """防御: 配置成 /internal/internal 也归一为单次前缀 (不重复拼接)。"""
    client, captured = _capture_client(f"{BASE}/internal/internal/")
    result = await client.set_tier("api_key_1", "starter", "VD1")
    assert result.ok is True
    assert captured["path"] == EXPECTED_PATH
    assert "/internal/internal" not in captured["path"]


def test_normalize_base_url_helper() -> None:
    """辅助函数单元验证: 各形态归一结果 + 不误伤其他路径段。"""
    normalize = InternalSetTierClient._normalize_base_url
    assert normalize(BASE) == BASE
    assert normalize(f"{BASE}/") == BASE
    assert normalize(f"{BASE}/internal") == BASE
    assert normalize(f"{BASE}/internal/") == BASE
    assert normalize(f"{BASE}/Internal") == BASE
    assert normalize(f"{BASE}/INTERNAL/") == BASE
    assert normalize("http://internal.test/internal") == "http://internal.test"
    # 不误伤: 其他以 internal 结尾的路径段 / 子路径 internal 保留
    assert normalize(f"{BASE}/foo_internal") == f"{BASE}/foo_internal"
    assert normalize(f"{BASE}/sub/internal") == f"{BASE}/sub"
    # 空值安全
    assert normalize("") == ""
