"""CLI 行为与退出码测试。

两种手段并用：
  · **子进程**测真实 exit code（`--help` / `--version` / `subs` / `leads` / `add`
    这些路径不读 key、不联网，在「有 .env 的开发仓库」里也安全）。
  · **同进程** `main()` + `monkeypatch.delenv` 测「缺 key」的友好提示 ——
    这样即使开发仓库根目录有 `.env`（会在 `config` 导入时把真实 key 塞进
    `os.environ`），我们也能确定性地把 key 删掉，不依赖「环境本来没 key」。
    缺 key 时 CLI 在任何网络请求之前就 `SystemExit`，所以同进程调用也不会联网。

隔离：子进程显式清掉 DEEPSEEK_API_KEY，并把 VIBELOCAL_HOME / VIBELOCAL_DB
指到 tmp_path —— 不碰真实 key，也不碰 ~/.vibelocal。
"""
import os
import subprocess
import sys

import pytest


def _child_env(tmp_path):
    env = dict(os.environ)
    for k in ("DEEPSEEK_API_KEY", "VIBEDOLLAR_DB"):
        env.pop(k, None)
    home = tmp_path / "cli_home"
    home.mkdir(parents=True, exist_ok=True)
    env["VIBELOCAL_HOME"] = str(home)
    env["VIBELOCAL_DB"] = str(home / "vibelocal.db")
    return env


def _run(repo_root, tmp_path, *args):
    return subprocess.run(
        [sys.executable, "-m", "vibelocal", *args],
        cwd=str(repo_root),
        env=_child_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=90,
    )


# ── 子进程：真实 exit code ────────────────────────────────────
def test_help_exit_zero_lists_five_commands(repo_root, tmp_path):
    r = _run(repo_root, tmp_path, "--help")
    assert r.returncode == 0
    for cmd in ("find", "add", "run", "leads", "subs"):
        assert cmd in r.stdout, f"--help 应列出子命令 {cmd}"


def test_version(repo_root, tmp_path):
    r = _run(repo_root, tmp_path, "--version")
    assert r.returncode == 0
    assert "2.0.0" in r.stdout


def test_subs_on_empty_db(repo_root, tmp_path):
    r = _run(repo_root, tmp_path, "subs")
    assert r.returncode == 0
    assert "还没有订阅" in r.stdout


def test_leads_on_empty_db(repo_root, tmp_path):
    r = _run(repo_root, tmp_path, "leads")
    assert r.returncode == 0
    assert "（空）" in r.stdout


def test_add_works_without_key(repo_root, tmp_path):
    """实测行为：add 不校验 key（只写本地库），退出码 0。

    注意：`.env.example` 写「find / run / add 都会因缺 key 退出」，
    与实际不符 —— 见报告中的文档不一致项。
    """
    r = _run(repo_root, tmp_path, "add", "测试产品")
    assert r.returncode == 0
    assert "已订阅" in r.stdout


# ── 同进程：缺 key 的友好提示（对 .env 污染免疫）────────────
def test_find_without_key_raises_friendly_systemexit(monkeypatch):
    from vibelocal.cli import main

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(SystemExit) as ei:
        main(["find", "测试产品"])
    msg = str(ei.value.code)
    assert "DEEPSEEK_API_KEY" in msg
    assert "Traceback" not in msg


def test_run_without_key_raises_friendly_systemexit(monkeypatch):
    from vibelocal.cli import main

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(SystemExit) as ei:
        main(["run"])
    assert "DEEPSEEK_API_KEY" in str(ei.value.code)


def test_default_subcommand_required(monkeypatch):
    from vibelocal.cli import main

    with pytest.raises(SystemExit) as ei:
        main([])  # 没有子命令 → argparse error(SystemExit(2))
    assert ei.value.code == 2


# ── 子进程：缺 key 的真实退出码（仅保证无 .env 影响时执行）──
def test_find_without_key_real_exit_code(repo_root, tmp_path):
    if (repo_root / ".env").exists():
        pytest.skip("仓库根有 .env（会向子进程注入真实 key），此用例只在全新克隆里有意义")
    r = _run(repo_root, tmp_path, "find", "测试产品")
    assert r.returncode == 1, "缺 key 应以非零(1)退出"
    assert "DEEPSEEK_API_KEY" in r.stderr
    assert "Traceback" not in r.stderr, "应是友好提示，不是裸 traceback"


# ── 直接当脚本跑：必须用 -m ──────────────────────────────────
def test_direct_script_invocation_needs_dash_m(repo_root):
    """`python vibelocal/cli.py` 会 ModuleNotFoundError —— README 因此强调用 `-m`。

    这不是缺陷，是 Python 包布局的必然：把 cli.py 当脚本跑时仓库根不在
    sys.path，`import vibelocal` 失败。此用例把「必须 -m」固化成回归测试。
    """
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    r = subprocess.run(
        [sys.executable, str(repo_root / "vibelocal" / "cli.py"), "--help"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode != 0
    assert "ModuleNotFoundError" in r.stderr
