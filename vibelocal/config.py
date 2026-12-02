"""配置 —— 来自环境变量，可选从仓库根目录的 `.env` 补齐。

必须提供:
    DEEPSEEK_API_KEY    你的 LLM key（打分和扩词要用）

可选:
    VIBELOCAL_HOME      数据目录，默认 ~/.vibelocal
    VIBELOCAL_MODEL     模型名，默认沿用引擎里的 deepseek-v4-flash

优先级: 真实环境变量 > 仓库根目录 `.env` > 代码默认值。
（`.env` 只补缺失的变量，不会覆盖你在 shell 里显式设置的值。）
"""
import os
from dataclasses import dataclass
from pathlib import Path

# 仓库根 = 本包的上一级（pipeline/ 和 prompts/ 都在这）
ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"
ENV_FILE = ROOT / ".env"


def _load_env_file(path: Path = ENV_FILE) -> None:
    """把 `.env` 里的键值补进 os.environ（存在的不覆盖）。

    刻意保持极简，不是完整的 dotenv 实现：
      · 空行、`#` 开头的行跳过
      · `KEY=VALUE` 只按**第一个** `=` 切分
      · key/value 两端空白去掉；value 两端**成对**的引号剥掉
      · 兼容 `export KEY=VALUE` 写法
      · 不做变量插值、不支持多行值、不处理行内注释
      · 文件不存在 = 常态，静默跳过
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:                      # 没有 .env / 读不动 —— 都不该影响启动
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            # setdefault 而非赋值 —— 真实环境变量永远优先
            os.environ.setdefault(key, value)


_load_env_file()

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
