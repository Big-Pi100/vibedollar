"""M5: SolutionGenerator — need + benchmark → solution directions"""

import re
from pathlib import Path

from pipeline.config import Config
from pipeline.models import NeedClue, BenchmarkReport
from pipeline.grill import generate_solutions


def generate_solution(
    clue: NeedClue,
    benchmark: BenchmarkReport | None = None,
    config: Config | None = None,
) -> dict:
    """方案生成：基于需求+竞品数据生成商业方案。

    调用 grill.py 的 generate_solutions 生成 2-3 个方案方向，
    返回包含 selected 和 options 的结构化结果。

    Args:
        clue: NeedClue (来自 M3 输出)
        benchmark: 可选的 BenchmarkReport (来自 M4 输出)
        config: 配置（为 None 时自动创建）

    Returns:
        {"selected": str, "options": [{name, core_idea, gap, ...}]}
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

    return generate_solutions(clue, config, benchmark)
