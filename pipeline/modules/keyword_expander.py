"""M2: KeywordExpander — seed keywords → expanded KeywordSet"""
from pathlib import Path

from pipeline.config import Config
from pipeline.models import KeywordSet
from pipeline.llm import call_llm, load_prompt


def expand_keywords(
    seed: str | list[str],
    context: str = "",
    config: Config | None = None
) -> KeywordSet:
    """从种子词扩展出分类关键词集合。

    Args:
        seed: 种子词（产品名、短语或种子关键词列表）
        context: 可选的产品描述上下文
        config: 配置（为None时创建默认配置）

    Returns:
        按类别分组的 KeywordSet
    """
    if config is None:
        import os
        work_dir = Path(__file__).parent.parent.parent
        key = os.getenv("DEEPSEEK_API_KEY", "")
        config = Config(deepseek_key=key, prompt_dir=work_dir / "prompts")

    # 准备输入
    seed_text = " ".join(seed) if isinstance(seed, list) else seed
    inp = f"seed: {seed_text}\n"
    if context:
        inp += f"context: {context}"

    # 调用LLM
    prompt = load_prompt("keyword_expander.md", config)
    result = call_llm(prompt, inp, config)

    # 转换为KeywordSet
    return KeywordSet(
        pain_signals=result.get("pain_signals", []),
        demand_signals=result.get("demand_signals", []),
        intent_signals=result.get("intent_signals", []),
        competitor_signals=result.get("competitor_signals", []),
        broad_keywords=result.get("broad_keywords", []),
    )
