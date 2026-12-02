"""配置 —— 全部来自环境变量，没有配置文件，没有服务端。

必须提供:
    DEEPSEEK_API_KEY    你的 LLM key（打分和扩词要用）

可选:
    VIBELOCAL_HOME      数据目录，默认 ~/.vibelocal
    VIBELOCAL_MODEL     模型名，默认沿用引擎里的 deepseek-v4-flash
"""
import os
from dataclasses import dataclass
from pathlib import Path

# 仓库根 = 本包的上一级（pipeline/ 和 prompts/ 都在这）
ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"

HOME = Path(os.getenv("VIBELOCAL_HOME") or (Path.home() / ".vibelocal"))
DB_PATH = HOME / "vibelocal.db"

# ── 线索分级阈值 ──────────────────────────────────────
# LLM 给每条候选打 0-100 分（"这个人是不是正在要你卖的东西"）。
# 低于 MIN_SCORE 的丢弃，不写库。
MIN_SCORE = 20
STRONG_SCORE = 60     # 明确在要
MEDIUM_SCORE = 30     # 沾边，值得看一眼

# ── 检索预算 ─────────────────────────────────────────
# ArcticShift 是志愿者项目：请求要慢、要少、要有上限。
MAX_KEYWORDS = 8          # 每轮最多用几个扩展词
MAX_SUBS = 4              # 最多在几个版块里找
PER_QUERY_LIMIT = 5       # 关键词定向查询单次条数（超过 5 容易 422）
SWEEP_LIMIT = 60          # 单版块整轮扫的帖子上限
SWEEP_DAYS = 14           # 只看最近多少天
MAX_SCORE_BATCH = 40      # 每轮最多送多少条去打分（按互动量取前 N，控制 token）
KEYWORD_QUERIES = 2       # 在几个词上跑定向搜索（额外开销，别多）
SEARCH_DEADLINE = 120.0   # 整轮检索墙钟上限（秒）
SCORE_TIMEOUT = 90        # 打分超时（秒）


@dataclass
class Settings:
    deepseek_key: str
    db_path: Path
    model: str = "deepseek-v4-flash"


def settings(require_key: bool = False) -> Settings:
    """require_key=True 时才校验 DEEPSEEK_API_KEY（查线索不需要 key）。"""
    key = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if require_key and not key:
        raise SystemExit(
            "缺少 DEEPSEEK_API_KEY。\n"
            "  PowerShell:  $env:DEEPSEEK_API_KEY = \"sk-...\"\n"
            "然后重新运行。"
        )
    return Settings(
        deepseek_key=key,
        db_path=Path(os.getenv("VIBELOCAL_DB") or DB_PATH),
        model=os.getenv("VIBELOCAL_MODEL") or "deepseek-v4-flash",
    )


def engine_config(s: Settings):
    """构造引擎认的 Config（扩词/打分/翻译都用它）。"""
    from pipeline.config import Config

    return Config(
        deepseek_key=s.deepseek_key,
        prompt_dir=PROMPTS_DIR,
        llm_model=s.model,
    )
