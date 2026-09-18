"""M6: GrillValidator — solution → validated card"""

import re
from pathlib import Path

from pipeline.config import Config
from pipeline.models import NeedClue, GrillRound, SolutionCard
from pipeline.grill import run_grill_loop, finalize_solution


def validate_solution(
    clue: NeedClue,
    solution_set: dict,
    config: Config | None = None,
) -> SolutionCard:
    """方案验证：多轮质疑-修正-收敛循环。

    对 M5 选中的方案方向执行多轮 grill 压力测试，
    从 Technical/Behavioral/Market/Willingness/Acquisition 等角度
    反复质疑 → 修正 → 收敛，最终生成 SolutionCard。

    Args:
        clue: 原始需求线索 (NeedClue)
        solution_set: M5 的输出 {"selected": ..., "options": [...]}
        config: 配置（为 None 时自动创建）

    Returns:
        SolutionCard (含验证后的方案、置信度、关键风险、grill 轮次)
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

    selected = solution_set.get("selected", "")
    opts = solution_set.get("options", [])
    chosen: dict = {}
    for o in opts:
        if o.get("name") == selected:
            chosen = o
            break
    if not chosen and opts:
        chosen = opts[0]

    grill_rounds: list[GrillRound] = run_grill_loop(clue, chosen, config)
    card: SolutionCard = finalize_solution(grill_rounds, config, clue)
    return card
