"""M4: BenchmarkAnalyzer — need clue → competitive landscape"""

import re
from pathlib import Path

from pipeline.config import Config
from pipeline.models import NeedClue, BenchmarkReport
from pipeline.benchmark import run_benchmark


def analyze_benchmark(
    clue: NeedClue,
    config: Config | None = None,
) -> BenchmarkReport:
    """竞品分析：基于需求线索搜遍竞品市场。

    接收 M3 输出的 NeedClue，调用 benchmark.py 的 run_benchmark
    执行多轮搜索 + 产品提取 + verdict 判断 + 模式总结。

    Args:
        clue: NeedClue (来自 M3 输出)
        config: 配置（为 None 时自动创建）

    Returns:
        BenchmarkReport (含竞品列表/成功模式/失败模式/推荐策略)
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

    return run_benchmark(clue, config)
