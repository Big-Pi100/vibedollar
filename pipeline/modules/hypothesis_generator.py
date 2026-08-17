#!/usr/bin/env python3
"""需求假设生成 (M3 Chain-of-Why 精简版) — vibe_reddit product 模式专用

2026-08-14 核心功能补齐: 此前 product 模式直接用 M2 浅层扩展关键词,
跳过了"先分析根需求(用户为什么需要)→ 再针对性搜索"的关键步骤。
本模块: 产品描述 → LLM why_question 生成需求假设(含 search_keywords)
→ 拍平去重 → 返回搜索词列表。

保密: hypotheses/need/constraint/persona 是服务端内部中间产物,
不进 MCP 响应 (用户只看到搜索结果)。方法论不外显。
"""
import json
import re
from pathlib import Path

from pipeline.llm import call_llm, load_prompt
from pipeline.config import Config

MAX_KEYWORDS = 10  # v3.4: 5→10 (prowlo 每词 10 条快, 多词多召回; 之前 5 词源头少)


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
    # v3.2 (2026-08-16 用户定调): 30s 超时 + 失败直接报错 (不 fallback 原文)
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
