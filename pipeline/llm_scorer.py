#!/usr/bin/env python3
"""LLM 批打分模块 (P1: LLM 主流程评分, 规则兜底)。

vibe_reddit 返回的帖子+评论, 用 LLM 批打分判断:
  - relevant: 文本是否与产品相关
  - is_signal: 作者是否表达需求信号 (找方案/抱怨/想替换/购买意愿)
  - score: 0-100
  - reason: 简短理由

打包规则 (2026-08-16 用户定调, 已测试定案不再对比):
  - 单条不截断 (完整文本, 不丢信号)
  - 每批 ≤ 20 条
  - 每批总字符 ≤ 10000 (动态打包, 长文本自动降批)
  - 温度 0.1 (判定稳定优先)

失败语义: 返回 None → 调用方回退规则打分 (零 LLM 铁律的兜底)。
"""

import json
import re
import time
from pathlib import Path

import requests

# 打包约束 (定案, 不再测试)
MAX_BATCH_ITEMS = 20
MAX_BATCH_CHARS = 10000

# 打分温度 (0.1 = 判定稳定优先)
SCORE_TEMPERATURE = 0.1

# 批打分 prompt — 输出 JSON 数组 (与输入 id 一一对应)
BATCH_PROMPT = """你是客户调研分析师。

给定一个产品/需求描述, 和若干条 Reddit 帖子或评论,
对每条判断: ① 文本是否与产品相关 ② 作者是否表达需求信号
(正在找方案 / 抱怨现有工具 / 想替换 / 有购买意愿)

输入格式:
[{"id": 1, "text": "..."}, {"id": 2, "text": "..."}, ...]

输出严格 JSON (数组, 与输入一一对应):
[{"id": 1, "relevant": true, "is_signal": false, "score": 30, "reason": "简短理由"}, ...]

要求:
- 输出数组长度必须等于输入长度
- 每条独立判断, 不互相影响"""


def _pack_batches(items: list[dict]) -> list[list[dict]]:
    """双约束打包: 每批 ≤ MAX_BATCH_ITEMS 条 且 累计字符 ≤ MAX_BATCH_CHARS。

    单条不截断 (用户定调)。长文本自动降批。
    items: [{"id": int, "text": str}, ...]
    返回: 分批后的 [[{"id","text"}, ...], ...]
    """
    batches: list[list[dict]] = []
    i = 0
    n = len(items)
    while i < n:
        chunk: list[dict] = []
        total_chars = 0
        while i < n and len(chunk) < MAX_BATCH_ITEMS:
            it = items[i]
            chars = len(it["text"]) if isinstance(it["text"], str) else 0
            if chunk and total_chars + chars > MAX_BATCH_CHARS:
                break  # 总字符超限, 本批到此 (下批继续)
            chunk.append(it)
            total_chars += chars
            i += 1
        if not chunk:  # 单条超 10000 字 (极端) — 单独一批, 不能死循环
            chunk.append(items[i])
            i += 1
        batches.append(chunk)
    return batches


def batch_score(items: list[dict], product: str, config,
                timeout: int = 60) -> dict | None:
    """LLM 批打分。返回 {id: {"relevant","is_signal","score","reason"}} 或 None。

    items: [{"id": int, "text": str}, ...]
    product: 产品词 (判断相关的参照)
    失败 (网络/解析/异常) 返回 None → 调用方回退规则。
    """
    if not items:
        return {}
    try:
        results: dict = {}
        for chunk in _pack_batches(items):
            payload = [{"id": it["id"], "text": it["text"]} for it in chunk]
            ctx = f"product: {product}\n\n{json.dumps(payload, ensure_ascii=False)}"
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {config.deepseek_key}"},
                json={
                    "model": config.llm_model,
                    "messages": [
                        {"role": "system", "content": BATCH_PROMPT},
                        {"role": "user", "content": ctx[: config.input_chars]},
                    ],
                    "temperature": SCORE_TEMPERATURE,
                    "max_tokens": config.max_tokens,
                },
                timeout=timeout,
            )
            text = r.json()["choices"][0]["message"]["content"]
            # 解析 JSON 数组 (容错: 剥离 markdown 代码块)
            text = re.sub(r"^```(?:json)?\s*\n?", "", text.strip(), flags=re.MULTILINE)
            text = re.sub(r"\n?```\s*$", "", text, flags=re.MULTILINE)
            m = re.search(r"\[.*\]", text, re.S)
            if not m:
                return None
            arr = json.loads(m.group(0))
            for d in arr:
                if isinstance(d, dict) and "id" in d:
                    results[int(d["id"])] = {
                        "relevant": bool(d.get("relevant", False)),
                        "is_signal": bool(d.get("is_signal", False)),
                        "score": int(d.get("score", 0)),
                        "reason": d.get("reason", ""),
                    }
            time.sleep(0.2)  # 限速防 DeepSeek 限流
        return results
    except Exception:  # noqa: BLE001 — 失败回退规则, 不阻塞
        return None
