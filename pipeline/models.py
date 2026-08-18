"""PipeLine 数据模型 — dataclass 定义，供所有模块共享。

模块间传递的接口类型均在此定义，确保类型安全和自文档化。
共分为三类：
  1. Module Interface Types — 模块间输入/输出契约
  2. Loop / Analysis Types — 管线分析过程数据
  3. Post Result Types — 单条帖子完整分析结果
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


def bayesian_update(prior_pct: float, likelihood_ratio: float) -> float:
    """Odds-form Bayes' theorem.

    posterior_odds = prior_odds × likelihood_ratio
    posterior = posterior_odds / (1 + posterior_odds)

    Args:
        prior_pct: prior probability (0-100)
        likelihood_ratio: strength of evidence (>1 supports, <1 opposes)
    Returns:
        posterior probability (0-100)
    """
    p = max(0.001, min(0.999, prior_pct / 100.0))
    odds = p / (1 - p) * likelihood_ratio
    return odds / (1 + odds) * 100


# ════════════════════════════════════════════════════════════════
# Module Interface Types — used as module input/output contracts
# ════════════════════════════════════════════════════════════════

@dataclass
class KeywordSet:
    """M2 KeywordExpander 的输出：按类别分组的扩展关键词集合。

    Attributes:
        pain_signals: 表达挫败/烦恼/困难的信号词
        demand_signals: 表达需求/寻求替代方案的信号词
        intent_signals: 表达未满足愿望/需求的信号词
        competitor_signals: 提及竞品比较/切换/替代的信号词
        broad_keywords: 通用话题关键词，用于广泛搜索覆盖
    """
    pain_signals: list[str] = field(default_factory=list)
    demand_signals: list[str] = field(default_factory=list)
    intent_signals: list[str] = field(default_factory=list)
    competitor_signals: list[str] = field(default_factory=list)
    broad_keywords: list[str] = field(default_factory=list)


@dataclass
class RedditPost:
    """M1 RedditCollector 的输出：单条 Reddit 帖子结构化数据。

    Attributes:
        title: 帖子标题
        url: 帖子完整 URL
        subreddit: 所属 subreddit（含 r/ 前缀）
        author: 作者用户名（不含 u/ 前缀）
        score: Reddit 评分（upvotes）
        comments_count: 评论总数
        body: 帖子正文内容
        comments: 评论列表，每项为 {"author": str, "text": str}
    """
    title: str = ""
    url: str = ""
    subreddit: str = ""
    author: str = ""
    score: int = 0
    comments_count: int = 0
    body: str = ""
    comments: list[dict] = field(default_factory=list)
    search_keyword: str = ""   # M0 (2026-08-18): 来源词/来源sub (per-帖归因用)


@dataclass
class ProductInput:
    """M3 NeedInverter 的输入：待分析的产品/帖子描述。

    Attributes:
        description: 产品描述或 Reddit 帖子全文
        title: 可选标题
    """
    description: str = ""
    title: str = ""


@dataclass
class FoundProduct:
    """M4 BenchmarkAnalyzer 的产出：单个竞品/解决方案。

    Attributes:
        name: 产品名称
        category: 产品类别（underwear/device/app/service/surgery）
        source: 发现渠道（amazon/appstore/techcrunch/producthunt）
        url: 产品链接
        brief: 一句话描述
        status: 状态（active/funded/dead/unknown）
        solves_need: 是否解决了需求（yes/partial/no）
        why_still_complains: 用户为何仍抱怨
        verdict: 结论（promote/improve/replace/unclear）
    """
    name: str = ""
    category: str = ""
    source: str = ""
    url: str = ""
    brief: str = ""
    status: str = ""
    solves_need: str = ""
    why_still_complains: str = ""
    verdict: str = ""


@dataclass
class BenchmarkReport:
    """M4 BenchmarkAnalyzer 的输出：竞品分析报告。

    Attributes:
        search_queries: 搜索时使用的查询词列表
        products: 发现的竞品列表
        success_patterns: 成功模式总结
        failure_patterns: 失败模式/缺口总结
        base_rate_estimate: 基准成功率估算
        recommendation: 推荐策略（design_new/promote_existing/mixed）
        summary: 关键结论（供 Phase 3 使用）
    """
    search_queries: list[str] = field(default_factory=list)
    products: list[FoundProduct] = field(default_factory=list)
    success_patterns: list[str] = field(default_factory=list)
    failure_patterns: list[str] = field(default_factory=list)
    base_rate_estimate: str = ""
    recommendation: str = ""
    summary: str = ""


@dataclass
class NeedClue:
    """M3 NeedInverter 的输出：根因分析结果卡。

    Attributes:
        need: 用户的真实需求（非表面抱怨）
        constraint: 阻碍用户解决问题的因素
        persona: 同样受此约束的用户画像（可搜索）
        angle: 选定的分析角度（如 Social/psychological）
        keywords: 搜索关键词列表
        confidence: 置信度 0-100
        user_ids: 关联的 Reddit 用户 ID 列表
        audience_estimate: 各 hypothesis 搜索到的相关帖子总数估算
    """
    need: str = ""
    constraint: str = ""
    persona: str = ""
    angle: str = ""
    keywords: list[str] = field(default_factory=list)
    confidence: float = 0.0
    user_ids: list[str] = field(default_factory=list)
    audience_estimate: int = 0


@dataclass
class LoopResult:
    """Phase 1 完整分析结果：多轮循环的聚合输出。

    Attributes:
        rounds: 各轮分析记录
        total_confidence: 最终聚合置信度
        clue: 根因分析结论（NeedClue）
        classification: 帖子意图分类结果
    """
    rounds: list[LoopRound] = field(default_factory=list)
    total_confidence: float = 0.0
    clue: NeedClue = field(default_factory=NeedClue)
    classification: dict = field(default_factory=dict)


# ════════════════════════════════════════════════════════════════
# Loop / Analysis Types
# ════════════════════════════════════════════════════════════════

@dataclass
class LoopRound:
    """Phase 1 单轮分析记录。

    Attributes:
        level: 分析层级（1=根因分析）
        question: 本轮核心问题
        answer: LLM 返回的回答摘要
        keywords: 本轮使用的搜索关键词
        evidence: 搜索证据摘要（JSON 字符串）
        confidence: 本轮置信度
        retries: 重试次数
    """
    level: int
    question: str
    answer: str
    keywords: list[str] = field(default_factory=list)
    evidence: str = ""
    confidence: float = 0.0
    retries: int = 0


@dataclass
class Verification:
    """单条假设的验证方法描述。

    Attributes:
        method: 验证方法描述
        can_automate: 是否可自动化验证
        search_keywords: 验证用搜索关键词
        if_true: 验证为真时的结论
        if_false: 验证为假时的结论
    """
    method: str = ""
    can_automate: bool = True
    search_keywords: list[str] = field(default_factory=list)
    if_true: str = ""
    if_false: str = ""


@dataclass
class HypothesisStep:
    """Phase 2 的假设验证步骤。

    Attributes:
        hypothesis: 假设编号（H1/H1.5/H2/H2.5/H3/H4/H5）
        verification: 验证方法
        search_result: 搜索结果文本
        product_detail: 发现的产品细节
        update: 更新后的字段字典
        passed: 假设是否通过验证
        confidence_before: 验证前置信度
        confidence_after: 验证后置信度
        failure_analysis: H3 专有：失败分析结果
        grill_process: H3 专有：grill 过程记录
    """
    hypothesis: str
    verification: Verification = field(default_factory=Verification)
    search_result: str = ""
    product_detail: str = ""
    update: dict = field(default_factory=dict)
    passed: bool = False
    confidence_before: float = 0.0
    confidence_after: float = 0.0
    failure_analysis: dict = field(default_factory=dict)
    grill_process: dict = field(default_factory=dict)


@dataclass
class GrillRound:
    """M6 GrillValidator 的单轮压力测试记录。

    Attributes:
        round: 轮次编号
        layer: 压力测试层（Technical/Behavioral/Market/Willingness/Acquisition）
        questions: 本轮提问列表
        revised: 本轮修订后的方案字段
    """
    round: int
    layer: str
    questions: list[dict] = field(default_factory=list)
    revised: dict = field(default_factory=dict)


@dataclass
class SolutionCard:
    """M6 GrillValidator 的输出：最终方案卡片。

    Attributes:
        solution: 最终方案名称
        analogy: 跨行业类比
        zero_cost_verify: 零成本验证方法
        target_audience: 精炼后的目标用户画像
        key_risk: 经 grill 识别出的 #1 风险
        grill_rounds: 各轮 grill 记录
        confidence: 最终置信度
    """
    solution: str = ""
    analogy: str = ""
    zero_cost_verify: str = ""
    target_audience: str = ""
    key_risk: str = ""
    grill_rounds: list[GrillRound] = field(default_factory=list)
    confidence: float = 0.0


@dataclass
class PostResult:
    """完整管线对单条帖子的处理结果。

    Attributes:
        post_id: 帖子 ID
        title: 帖子标题
        prior: 初始先验信息
        loop: Phase 1 分析结果
        steps: Phase 2 各假设步骤记录
        grill_rounds: Phase 3 grill 记录
        final_confidence: 最终置信度
        final_phase: 最终到达的阶段编号
        feasibility: 可行性评级（high/medium/low）
        user_ids: 关联用户 ID 列表
    """
    post_id: str = ""
    title: str = ""
    prior: dict = field(default_factory=dict)
    loop: LoopResult = field(default_factory=LoopResult)
    steps: list[HypothesisStep] = field(default_factory=list)
    grill_rounds: list[GrillRound] = field(default_factory=list)
    final_confidence: float = 0.0
    final_phase: int = 0
    feasibility: str = "low"
    user_ids: list[str] = field(default_factory=list)
