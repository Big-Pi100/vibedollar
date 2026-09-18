"""输入造帖子模块：把假设或产品反推成 Phase 1 能吃的帖子 dict"""

import time
import re
from pipeline.config import Config
from pipeline.llm import call_llm, load_prompt


def fabricate_from_hypothesis(hypothesis: str, config: Config = None) -> dict:
    """入口 B: 一句话需求假设 → 包装成帖子格式
    
    Args:
        hypothesis: 需求假设文本，如"创业者需要一个自动挖掘 Reddit 需求的工具"
        config: 可选，传了会用 LLM 增强帖子质量
        
    Returns:
        post dict，可直接喂给 run_loop()
    """
    ts = int(time.time())
    
    if config:
        # 用 LLM 增强：把假设变成一篇真实的抱怨帖
        prompt_text = load_prompt("fabricate_hypothesis.md", config)
        result = call_llm(prompt_text, f"Hypothesis: {hypothesis}", config)
        post = _normalize(result, hypothesis)
        post["id"] = f"synthetic/hypothesis-{ts}"
        return post
    
    # 无 LLM：简单包装
    return {
        "id": f"synthetic/hypothesis-{ts}",
        "title": hypothesis[:120],
        "body": hypothesis,
        "comments": [],
        "score": 0,
    }


def fabricate_from_product(product_desc: str, config: Config) -> dict:
    """入口 C: 产品/商业模式描述 → 反推需求 → 帖子格式
    
    Args:
        product_desc: 产品描述，如"我做一个 SaaS，月订阅 29 刀，帮创业者分析 Reddit 需求"
        config: 必需，需要 LLM 反推需求
        
    Returns:
        post dict，可直接喂给 run_loop()
    """
    ts = int(time.time())
    
    # 用 invert_product prompt 反推
    prompt = load_prompt("invert_product.md", config)
    context = f"Product / Business Model:\n{product_desc}"
    result = call_llm(prompt, context, config)
    
    post = _normalize(result, product_desc)
    post["id"] = f"synthetic/product-{ts}"
    # 把反推出来的 need/constraint 也带回 — 后续做一致性比较用
    post["_inferred_need"] = result.get("inferred_need", "")
    post["_inferred_constraint"] = result.get("inferred_constraint", "")
    
    return post


def _normalize(raw: dict, fallback_text: str) -> dict:
    """从 LLM 输出中提取标准帖子字段，缺失用 fallback"""
    title = (raw.get("title") or "").strip()
    body = (raw.get("body") or "").strip()
    comments = raw.get("comments") or []
    
    # 限制评论数
    comments = comments[:5]
    # 确保评论有 author 和 text
    cleaned = []
    for c in comments:
        if isinstance(c, dict) and c.get("author") and c.get("text"):
            cleaned.append({
                "author": str(c["author"]).strip(),
                "text": str(c["text"]).strip()[:500],
            })
    
    # 如果没有 title 和 body，用原始输入
    if not title and not body:
        title = fallback_text[:120]
        body = fallback_text
    
    return {
        "id": "synthetic/_tmp_",
        "title": title[:200],
        "body": body[:5000],
        "comments": cleaned,
        "score": 0,
    }


def is_synthetic(post: dict) -> bool:
    """判断一条帖子是否是合成输入"""
    pid = post.get("id", "")
    return pid.startswith("synthetic/")
