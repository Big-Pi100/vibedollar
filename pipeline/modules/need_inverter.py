"""M3: NeedInverter — product description → root need analysis"""

import re
from pathlib import Path

from pipeline.config import Config
from pipeline.models import NeedClue
from pipeline.loop import run_loop


def analyze_need(
    description: str,
    title: str = "",
    config: Config | None = None,
) -> NeedClue:
    """根因分析：从产品描述或帖子内容提取核心需求。

    Args:
        description: 产品描述或帖子正文
        title: 标题（可选）
        config: 配置（为None时自动创建）

    Returns:
        提取的 NeedClue（含 need/constraint/persona/angle/confidence）
    """
    if config is None:
        work_dir = Path(__file__).parent.parent.parent
        old_file = work_dir / "pipeline.py"
        key = ""
        if old_file.exists():
            content = old_file.read_text(encoding="utf-8")
            m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', content)
            if m:
                key = m.group(1)
        config = Config(deepseek_key=key, prompt_dir=work_dir / "prompts")

    # 构造帖子格式（run_loop 需要 dict 形式）
    post = {
        "title": title or description[:60],
        "body": description,
        "comments": [],
    }

    result = run_loop(post, config)
    return result.clue
