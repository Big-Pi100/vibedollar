"""LLM 调用 + prompt 管理"""

import json
import re
import time
from pathlib import Path

import requests

from pipeline.config import Config


def load_prompt(name: str, config: Config) -> str:
    """读取 prompts/{name} 文件"""
    return (config.prompt_dir / name).read_text(encoding="utf-8")


def load_all_prompts(config: Config) -> dict:
    """加载所有 prompt 到字典"""
    return {
        "prior": load_prompt("prior.md", config),
        "failure_analysis": load_prompt("failure_analysis.md", config),
        "grill": {
            1: load_prompt("grill_1.md", config),
            2: load_prompt("grill_2.md", config),
            3: load_prompt("grill_3.md", config),
            4: load_prompt("grill_4.md", config),
            5: load_prompt("grill_5.md", config),
        },
        "grill_resolve": load_prompt("grill_resolve.md", config),
        "revise": load_prompt("revise.md", config),
        "hypotheses": load_prompt("hypotheses.md", config),
        "verify": load_prompt("verify.md", config),
        "update": load_prompt("update.md", config),
        "why_question": load_prompt("why_question.md", config),
        "why_evaluate": load_prompt("why_evaluate.md", config),
        "solution": load_prompt("solution.md", config),
        "benchmark": load_prompt("benchmark.md", config),
        "convergence": load_prompt("convergence.md", config),
        "h3_final": load_prompt("h3_final.md", config),
        "classify_posts": load_prompt("classify_posts.md", config),
        "keyword_expander": load_prompt("keyword_expander.md", config),
    }


def call_llm(prompt: str, context: str, config: Config, max_tokens: int = None,
             timeout: int = None) -> dict:
    """调用 DeepSeek API，返回 JSON 响应

    v2.9.3: timeout 参数覆盖 config.llm_timeout (关键路径可传短超时, 如关键词扩展 12s,
    避免 DeepSeek 慢时拖慢 vibe_reddit 查询 300s)。
    """
    mt = max_tokens or config.max_tokens
    tmo = timeout or config.llm_timeout
    # v2.9.3: 短超时(<30s)只试 1 次 — 关键路径(关键词扩展)快速降级, 不 3×12s=36s 拖慢
    attempts = 1 if tmo < 30 else 3
    for attempt in range(attempts):
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {config.deepseek_key}"},
                json={
                    "model": config.llm_model,
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": context[: config.input_chars]},
                    ],
                    "temperature": config.llm_temperature,
                    "max_tokens": mt,
                    # v4.4 (2026-08-18 容量测试发现): DeepSeek v4-flash 思考模式默认开启
                    # → 简单抽取任务也先输出 reasoning_content, content 可能为空 → JSON 解析失败
                    # 我们全是 抽取/分类/格式化 任务 → 关思考 (更快更便宜, 文档建议抽取分类时关闭)
                    "thinking": {"type": "disabled"},
                },
                timeout=tmo,
            )
            msg = r.json()["choices"][0]["message"]
            text = msg.get("content") or msg.get("reasoning_content") or ""
            # 剥离markdown代码块包裹
            text = re.sub(r"^```(?:json)?\s*\n?", "", text.strip(), flags=re.MULTILINE)
            text = re.sub(r"\n?```\s*$", "", text, flags=re.MULTILINE)
            # 健壮的 JSON 提取：逐层找匹配的 {} (2026-08-20: +[] 数组支持)
            depth = 0
            start = -1
            for i, c in enumerate(text):
                if c == "{":
                    if depth == 0:
                        start = i
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0 and start >= 0:
                        return json.loads(text[start:i+1])
            # fallback: regex 对象 → 数组 (2026-08-20: 纯数组返回被 {"raw"} 吞掉,
            # 修复 — word_initializer 批量初始化发现)
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group())
            match_arr = re.search(r"\[.*\]", text, re.DOTALL)
            if match_arr:
                return json.loads(match_arr.group())
            return {"raw": text[:200]}
        except Exception as e:
            if attempt < 2:
                time.sleep(5)
            else:
                return {"error": str(e)}


def detect_lang(text: str) -> str:
    """检测文本语言：en / zh"""
    cn = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    en = sum(1 for c in text if c.isalpha())
    total = cn + en
    if total == 0:
        return "en"
    return "zh" if (cn / total) > 0.2 else "en"
