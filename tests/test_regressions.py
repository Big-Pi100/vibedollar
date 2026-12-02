"""回归测试 —— 锁住本轮裁剪/修复中修掉的缺陷，防止回退。

覆盖：
  · F1：`import vibelocal.__main__` 不得执行 CLI（需 `if __name__ == "__main__"` 守卫）
  · F4：缺提示词文件时必须抛**消息明确**的 RuntimeError（点名文件），
        且 `prompt_version="B"` 在 v2 缺失时能真正回退到 A。
全程离线：缺文件/RuntimeError 路径不打任何网络请求。
"""
import os
import subprocess
import sys

import pytest

import pipeline.modules.hypothesis_generator as hg
from pipeline.config import Config


# ── F1：__main__ 导入守卫 ───────────────────────────────────
def test_importing_main_module_does_not_run_cli(repo_root, tmp_path):
    """修复前：`import vibelocal.__main__` 直接 sys.exit(main()) → SystemExit(2)。

    修复后：有 `if __name__ == "__main__":` 守卫，导入应安全返回。
    """
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    env["VIBELOCAL_HOME"] = str(tmp_path / "home")
    env["VIBELOCAL_DB"] = str(tmp_path / "home" / "vibelocal.db")
    r = subprocess.run(
        [sys.executable, "-c", "import vibelocal.__main__; print('IMPORT_OK')"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, (
        f"导入 __main__ 不应执行 CLI/退出；实际 rc={r.returncode}, stderr={r.stderr!r}"
    )
    assert "IMPORT_OK" in r.stdout
    assert "the following arguments are required" not in r.stderr


# ── F4：缺提示词的明确报错 + v2→A 回退 ─────────────────────
def test_missing_prompt_raises_clear_runtimeerror(tmp_path):
    """prompts 目录为空时，必须抛点名文件的 RuntimeError（而非裸 FileNotFoundError）。"""
    cfg = Config(deepseek_key="sk-test-not-real", prompt_dir=tmp_path)  # 空目录
    with pytest.raises(RuntimeError) as ei:
        hg.generate_search_keywords_with_angles("a product", cfg, prompt_version="A")
    msg = str(ei.value)
    assert "product_why.md" in msg, f"错误信息应点名缺失的文件: {msg!r}"
    assert "提示词" in msg


def test_prompt_v2_missing_falls_back_to_a(tmp_path, monkeypatch):
    """prompt_version='B' 但 product_why_v2.md 不存在时，应回退到 product_why.md 并继续。

    打桩掉角度提取与逐角度生成，避免任何网络调用。
    """
    (tmp_path / "product_why.md").write_text("PROMPT", encoding="utf-8")
    monkeypatch.setattr(hg, "_extract_angles", lambda *a, **k: ["angle-1"])
    monkeypatch.setattr(
        hg, "_gen_for_angle",
        lambda *a, **k: [{"kw": "fallback-kw", "angle": "angle-1"}],
    )
    cfg = Config(deepseek_key="sk-test-not-real", prompt_dir=tmp_path)
    out = hg.generate_search_keywords_with_angles("a product", cfg, prompt_version="B")
    assert out, "v2 缺失时应回退到 A 并产出关键词，而不是抛错"
    assert out[0]["kw"] == "fallback-kw"


def test_both_prompts_missing_raises_runtimeerror(tmp_path):
    """A、B 两条 prompt 都缺时，也要抛明确 RuntimeError（提示回退也没了）。"""
    cfg = Config(deepseek_key="sk-test-not-real", prompt_dir=tmp_path)
    with pytest.raises(RuntimeError) as ei:
        hg.generate_search_keywords_with_angles("a product", cfg, prompt_version="B")
    msg = str(ei.value)
    assert "product_why" in msg
