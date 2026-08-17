from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    deepseek_key: str
    prompt_dir: Path
    data_file: Path = None
    max_loop_depth: int = 6
    max_retries: int = 3
    max_tokens: int = 65536
    input_chars: int = 64000
    search_results: int = 10
    llm_timeout: int = 300
    page_fetch_timeout: int = 8
    single_post: bool = False
    llm_model: str = "deepseek-v4-flash"
    llm_temperature: float = 0.3
    batch_log_path: str = "data/batch_import.log"
    checkpoint_path: str = "data/batch_import_progress.json"
    # ── Phase 2 内容增强（enrich）参数 ──
    # 铁律：所有 call_llm 禁止硬编码/独立限制 max_tokens，统一用 config.max_tokens（65536）；
    #       输入截断统一用 config.input_chars（64000）驱动。此处只新增 enrich_* 字段，
    #       绝不允许修改上面任何现有字段值。
    enrich_enabled: bool = True          # 是否启用字段补全流水线
    enrich_log_path: str = "data/enrich.log"          # enrich 文件日志
    enrich_checkpoint_path: str = "data/enrich_progress.json"  # enrich checkpoint（幂等）
    daily_enrich_limit: int = 30          # 每日批量回填条数上限（字段 + 故事各 30）
    enrich_retry_max: int = 2             # 单案例故事重试次数上限（JSON/查重/断言失败）
    enrich_spotcheck_ratio: float = 0.1   # 每批人工抽检比例（默认 ≥10%）
