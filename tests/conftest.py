"""pytest 公共装置 —— 离线 + 环境隔离。

三条铁律在这个文件里强制落地：

1. **绝不联网**：所有测试被 `_no_network` 自动装置拦死 socket.connect /
   create_connection，任何真实外网访问都会以 AssertionError 立即失败。
   需要「假响应」的用例自行 monkeypatch `requests.post` 打桩。

2. **绝不碰 ~/.vibelocal**：`_isolated_env` 自动装置把 `VIBELOCAL_HOME` /
   `VIBELOCAL_DB` 指到 pytest 的 `tmp_path`，每个用例一个全新的空目录。

3. **绝不依赖真实 key**：`_isolated_env` 每例显式 `delenv("DEEPSEEK_API_KEY")`。
   为什么必须显式删：`vibelocal/config.py` 在**模块导入时**会从仓库根目录的
   `.env` 往 `os.environ` 里 `setdefault` 真实 key（见 `_load_env_file`），
   在开发机上跑的测试可能被 `.env` 污染。所以「缺 key」类断言不能依赖
   「环境里本来没有」，必须显式清掉。
"""
import os
import socket
from pathlib import Path

# 语言：中文
# —— 在导入任何 vibelocal 模块之前先清掉 key，减少 .env 渗漏窗口 ——
for _k in ("DEEPSEEK_API_KEY", "VIBEDOLLAR_DB"):
    os.environ.pop(_k, None)

REPO_ROOT = Path(__file__).resolve().parent.parent

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """仓库根目录（tests/ 的上一级）。"""
    return REPO_ROOT


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    """每例把数据目录指到 tmp_path，并显式清掉 key。"""
    home = tmp_path / "vibelocal_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VIBELOCAL_HOME", str(home))
    monkeypatch.setenv("VIBELOCAL_DB", str(home / "vibelocal.db"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("VIBEDOLLAR_DB", raising=False)
    return home


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """任何真实外网连接都直接判失败（证明测试是离线的）。"""

    def _blocked(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError(
            "离线测试禁止真实网络访问（socket.connect 被拦截）。"
            "请用 monkeypatch 打桩外部依赖。"
        )

    monkeypatch.setattr(socket.socket, "connect", _blocked, raising=True)
    monkeypatch.setattr(socket, "create_connection", _blocked, raising=True)
    yield
