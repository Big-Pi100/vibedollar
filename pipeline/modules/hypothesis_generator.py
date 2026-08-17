#!/usr/bin/env python3
"""需求假设生成 (M3 Chain-of-Why 精简版) — vibe_reddit product 模式专用

2026-08-14 核心功能补齐: 此前 product 模式直接用 M2 浅层扩展关键词,
跳过了"先分析根需求(用户为什么需要)→ 再针对性搜索"的关键步骤。
本模块: 产品描述 → LLM why_question 生成需求假设(含 search_keywords)
→ 拍平去重 → 返回搜索词列表。

保密: hypotheses/need/constraint/persona 是服务端内部中间产物,
不进 MCP 响应 (用户只看到搜索结果)。方法论不外显。

2026-08-17 (用户方案): M3 并行化 — 先并行提取角度, 再每角度一次调用并行生成词。
单次调用生成 15-60 词 → 45s 超时 (慢); 角度并行: 4 角度 × 每角度 1 调用 ≈ 单次耗时。
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from pipeline.llm import call_llm, load_prompt
from pipeline.config import Config

MAX_KEYWORDS = 10  # v3.4: 5→10 (prowlo 每词 10 条快, 多词多召回; 之前 5 词源头少)
MAX_ANGLES = 4     # 角度并行数 (2026-08-17: 4 角度 × 每角度 1 调用并行)
ANGLE_TIMEOUT = 40  # 每角度单次调用超时 (并行下 DeepSeek 并发降速, 40s 平衡)


# 角度提取指令 — 独立精简 prompt (2026-08-17: 完整 prompt+后缀会被忽略, 改独立轻量)
_ANGLE_PROMPT = """你是客户调研分析师。给定一个产品描述, 列出 3-4 个"谁需要它、为什么需要"的假设角度 (每个角度 = 一类人群+核心痛点)。

输出严格 JSON (无其他文本):
{"hypotheses": [{"angle": "人群+痛点, 一句话"}, ...]}

要求:
- 3-4 个角度, 覆盖不同人群/不同痛点
- angle 用中文描述人群+痛点 (如 "小店主: 手工记账库存不准, 盘点耗时")
- 只输出角度, 不要输出搜索词/root_cause/need 等字段"""


def _extract_angles(product: str, config: Config, prompt: str,
                    prompt_version: str) -> list[str]:
    """一次轻量调用提取角度清单 (3-4 个, 无词)。失败返回空。"""
    ctx = (f"level: 1\ntask: analyze this product from multiple angles and "
           f"find who needs it and why\n\nproduct: {product}")
    result = call_llm(_ANGLE_PROMPT, ctx, config, timeout=30)
    if not isinstance(result, dict) or result.get("error"):
        return []
    angles = []
    for h in result.get("hypotheses") or []:
        a = str(h.get("angle") or "").strip()
        if a and a not in angles:
            angles.append(a)
    return angles[:MAX_ANGLES]


# 单角度生成指令 — 2026-08-17 v3.4: 每角度独立精简 prompt (不再复用完整 prompt)
# 根因: 完整 prompt 要求 3-5 假设×5-12词 → 单角度调用仍生成 15-60 词 → 并行无收益
# 精简版: 1 假设 × 3-5 词, 无冗余字段 → 输出小 → 单次 5-10s → 4 并行 ≈ 10s
# A/B: 版本由 ctx 传入 (A=分析型短语 / B=用户原话 verbatim, 保持对照差异)
_SINGLE_ANGLE_PROMPT = """你是客户调研分析师。给定产品描述和一个假设角度, 生成该角度人群会使用的真实搜索词。

角度 = 一类人群 + 核心痛点。生成 3-5 个这类人表达痛点时真实会打出的搜索短语:
- 抱怨类 ("库存老是记错" "每次对不上账")
- 求方案类 ("库存管理软件推荐" "记账有什么工具")
- 对比类 ("excel记账够用吗" "哪个库存软件好用")
- 短短语 2-5 个词, 小写, 不要引号, 不要产品名/营销语
- {style_rule}

输出严格 JSON (无其他文本):
{{"hypotheses": [{{"angle": "<输入的 angle>", "search_keywords": ["3-5 个搜索短语"]}}]}}
只输出 1 个 hypothesis, 不要输出 root_cause/need/constraint/persona 等其他字段。"""


def _gen_for_angle(angle: str, product: str, config: Config, prompt: str,
                   prompt_version: str) -> list[dict]:
    """单个角度一次调用生成搜索词 (3-5 个)。失败返回空。

    v3.4: 使用独立精简 prompt (_SINGLE_ANGLE_PROMPT) — 1 假设×3-5词,
    输出小 → 单次 5-10s (完整 prompt 曾导致单次 15-40s, 并行无收益)。
    A/B 风格差异: B 版 verbatim 原话 (保持阶段 2.4 对照)。
    """
    style_rule = ("用用户的原话表达 — 模仿他们真的会输入的内容, 含口语/缩写/拼写错误, "
                  "不要润色成营销语言") if prompt_version == "B" else (
                      "用分析出的痛点短语 — 简洁描述该人群的问题表达")
    ctx = f"product: {product}\n\nangle: {angle}\n\n{style_rule}"
    result = call_llm(_SINGLE_ANGLE_PROMPT.format(style_rule=style_rule),
                      ctx, config, timeout=ANGLE_TIMEOUT)
    if not isinstance(result, dict) or result.get("error"):
        return []
    tag = f"B:{angle}" if prompt_version == "B" else f"A:{angle}"
    out = []
    # 精简 prompt 只输出 1 hypothesis — 直接取所有 hypotheses 的词 (角度已在 prompt 固定)
    for h in result.get("hypotheses") or []:
        for kw in h.get("search_keywords") or []:
            kw = str(kw).strip()
            if kw:
                out.append({"kw": kw, "angle": tag})
    return out[:3]


def generate_search_keywords(product: str, config: Config | None = None) -> list[str]:
    """从产品描述生成需求假设驱动的搜索词列表。

    流程: why_question prompt → hypotheses[].search_keywords → 拍平去重 → 截断。
    失败返回空列表 (调用方降级 M2)。
    """
    if config is None:
        work_dir = Path(__file__).parent.parent.parent
        config = Config(deepseek_key="", prompt_dir=work_dir / "prompts")

    prompt = load_prompt("product_why.md", config)
    if not prompt:
        return []

    ctx = f"level: 1\ntask: analyze this product from multiple angles and find who needs it and why\n\nproduct: {product}"
    # v3.2 (2026-08-16 用户定调): 超时 30s (实测 DeepSeek 23.7s 是常态, 12s 太紧
    # 导致 M3 一直失败 fallback 原文 — 假设角度的核心价值从未上线);
    # 失败直接报错 (不静默返回空, 不 fallback 原文 — 原文搜索没有角度溯源价值)
    result = call_llm(prompt, ctx, config, timeout=45)
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError(f"M3 关键词扩展失败: {result.get('error') if isinstance(result, dict) else result}")

    hypotheses = result.get("hypotheses") or []
    flat: list[str] = []
    for h in hypotheses:
        for kw in h.get("search_keywords") or []:
            kw = str(kw).strip()
            if kw and kw not in flat:
                flat.append(kw)
    # 需要能追溯到 product 的兜底: 无假设词时用产品名
    if not flat:
        return []
    return flat[:MAX_KEYWORDS]


def generate_search_keywords_with_angles(
    product: str, config: Config | None = None, prompt_version: str = "A"
) -> list[dict]:
    """v2.8.2 (扩词溯源): 生成搜索词并保留「词 → 假设角度」映射。

    与 generate_search_keywords 同链路, 但返回带来源:
      [{"kw": "solo dev workflow", "angle": "developer workflow 角度"}, ...]

    用途: 扩词反馈闭环 — 低效扩词溯源到假设角度 → 修改正向提示词
    (product_why.md), 而非负例 (用户 2026-08-16 明确: 负例没用,
    要溯源到角度源头, 改正向提示词引导)。

    A/B 对照 (阶段 2.4): prompt_version="A" 用 product_why.md, "B" 用
    product_why_v2.md (存在时)。angle 前缀标记版本 (A:/B:), 供返回率对比。
    """
    if config is None:
        work_dir = Path(__file__).parent.parent.parent
        config = Config(deepseek_key="", prompt_dir=work_dir / "prompts")

    prompt_name = "product_why.md" if prompt_version != "B" else "product_why_v2.md"
    prompt = load_prompt(prompt_name, config)
    if not prompt:
        if prompt_version == "B":
            prompt = load_prompt("product_why.md", config)  # v2 不存在 → fallback A
            prompt_version = "A"
    if not prompt:
        return []

    ctx = f"level: 1\ntask: analyze this product from multiple angles and find who needs it and why\n\nproduct: {product}"

    # v3.3 (2026-08-17 用户方案): M3 两段式并行 —
    #   [1] 轻量提取角度清单 (1 调用, 秒级)
    #   [2] 每角度一次调用生成词 (并行 MAX_ANGLES) → 总耗时 ≈ 单次调用
    #   角度提取失败 → fallback 单次全量生成 (旧路径, 兼容)
    angles = _extract_angles(product, config, prompt, prompt_version)
    if angles:
        out: list[dict] = []
        seen: set[str] = set()
        with ThreadPoolExecutor(max_workers=min(MAX_ANGLES, len(angles))) as ex:
            futs = {ex.submit(_gen_for_angle, a, product, config, prompt,
                              prompt_version): a for a in angles}
            # v3.3: 等所有角度完成 (每角度已限词数 → 合并自然多样), 不提前 break
            for fut in as_completed(futs):
                try:
                    items = fut.result()
                except Exception:  # noqa: BLE001 — 单角度失败跳过
                    continue
                for item in items or []:
                    kw = item["kw"]
                    if kw and kw not in seen:
                        seen.add(kw)
                        out.append(item)
        if out:
            return out[:MAX_KEYWORDS]
        # 角度并行全失败 → 落到下方全量生成兜底

    # fallback: 单次全量生成 (旧路径 — 角度提取失败或并行产出为空)
    result = call_llm(prompt, ctx, config, timeout=45)
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError(f"M3 关键词扩展失败: {result.get('error') if isinstance(result, dict) else result}")

    hypotheses = result.get("hypotheses") or []
    out: list[dict] = []
    seen: set[str] = set()
    for h in hypotheses:
        angle = str(h.get("angle") or "").strip() or "未命名角度"
        if prompt_version == "B":
            angle = f"B:{angle}"  # 版本标记 (反馈按版本对比)
        elif not angle.startswith("A:"):
            angle = f"A:{angle}"
        for kw in h.get("search_keywords") or []:
            kw = str(kw).strip()
            if kw and kw not in seen:
                seen.add(kw)
                out.append({"kw": kw, "angle": angle})
    return out[:MAX_KEYWORDS]
