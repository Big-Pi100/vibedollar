"""QA 验证脚本：用管线架构文档作为输入，调用 fabricate_from_product()
检查 invert_product.md 提示词是否从"功能(WHAT)"穿透到"需求(WHY)"。

这是 Round 1 的实际 LLM 调用，用于收集真实输出供断言分析。
"""

import sys
import re
import json
from pathlib import Path

# 确保项目根目录在 sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.config import Config
from pipeline.fabricate import fabricate_from_product


def build_config() -> Config:
    """与 cli._get_config() 一致：从 pipeline.py 读取 API key"""
    old_file = PROJECT_ROOT / "pipeline.py"
    key = ""
    if old_file.exists():
        content = old_file.read_text(encoding="utf-8")
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', content)
        if m:
            key = m.group(1)
    return Config(
        deepseek_key=key,
        prompt_dir=PROJECT_ROOT / "prompts",
    )


def main():
    config = build_config()
    if not config.deepseek_key:
        print("ERROR: 未找到 DEEPSEEK_KEY，无法调用 LLM")
        sys.exit(1)

    doc_path = PROJECT_ROOT / "docs" / "对抗分析管线文档.md"
    doc = doc_path.read_text(encoding="utf-8")
    print(f"输入文档长度: {len(doc)} 字符")

    post = fabricate_from_product(doc, config)

    print("\n" + "=" * 70)
    print("fabricate_from_product 输出")
    print("=" * 70)
    print(f"Title: {post.get('title')}")
    print(f"\nBody ({len(post.get('body', ''))} chars):")
    print(post.get("body", ""))
    print(f"\nInferred Need: {post.get('_inferred_need')}")
    print(f"Inferred Constraint: {post.get('_inferred_constraint')}")
    print(f"\nComments ({len(post.get('comments', []))}):")
    for c in post.get("comments", []):
        print(f"  [{c.get('author')}] {c.get('text', '')[:150]}")

    print("\n" + "=" * 70)
    print("完整 JSON dump（供断言分析）")
    print("=" * 70)
    print(json.dumps(post, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
