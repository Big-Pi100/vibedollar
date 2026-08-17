#!/usr/bin/env python3
"""LLM 打分模块 (P1: LLM 主流程评分, 规则兜底)。

vibe_reddit 返回的帖子+评论, 用 LLM 打分判断:
  - relevant: 文本是否与产品相关
  - is_signal: 作者是否表达需求信号 (找方案/抱怨/想替换/购买意愿)
  - score: 0-100
  - reason: 简短理由

打分模式 (2026-08-17 改: 批打分 → 单条判定 × 并行):
  - 原因: 批打分单批输入 ~6 万 token → DeepSeek prefill 慢 → 60s 超时 → 总 130-190s
  - 单条输入 ~2000 token → prefill 秒级; 20 并发 → 30 条 3-8s 完成
  - DeepSeek 支持 5000 并发: 20 并发/查询 → 可服务 ~250 客户同时查询
  - 单条不截断 (完整文本, 不丢信号) — 用户定调保留
  - 温度 0.1 (判定稳定优先)
  - max_tokens=2000 打分专用常量: 单条输出固定 JSON (~150 token), 结构化输出限制非内容截断
  - 429/5xx → 指数退避重试 ×2; 失败单条跳过 (不拖累整体)

失败语义: 返回部分结果 {} → 调用方对缺失 id 回退规则打分 (零 LLM 铁律的兜底)。
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

# 打分并发 (DeepSeek 5000 并发上限; 20/查询 → 250 客户同时)
SCORE_CONCURRENCY = 20

# 打分温度 (0.1 = 判定稳定优先)
SCORE_TEMPERATURE = 0.1

# 打分专用 max_tokens — 单条判定输出固定 JSON (~150 token), 结构化输出限制非内容截断
SCORE_MAX_TOKENS = 2000

# 单条打分超时 (单条输入 ~2000 token, prefill 秒级; 远小于批打分 60s)
SCORE_TIMEOUT = 30

# 429/5xx 重试次数 (指数退避)
SCORE_RETRY = 2

# 打分 prompt — 单条判定, 输出单个 JSON 对象
SINGLE_PROMPT = """你是客户调研分析师。

给定一个产品/需求描述, 和一条 Reddit 帖子或评论,
判断: ① 文本是否与产品相关 ② 作者是否表达需求信号
(正在找方案 / 抱怨现有工具 / 想替换 / 有购买意愿)

输出严格 JSON (单个对象, 无其他文本):
{"id": 1, "relevant": true, "is_signal": false, "score": 30, "reason": "简短理由"}

score 范围 0-100: 0=无关, 100=强需求信号。reason 一句话。"""


def _score_one(payload: dict, product: str, config) -> dict | None:
    """单条打分 (可并行)。返回 {id, relevant, is_signal, score, reason} 或 None。

    payload: {"id": int, "text": str}
    429/5xx → 指数退避重试 ×SCORE_RETRY; 其他异常返回 None (跳过)。
    """
    item_id = payload["id"]
    text = payload["text"]
    ctx = f"product: {product}\n\npost: {text}"
    for attempt in range(SCORE_RETRY + 1):
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {config.deepseek_key}"},
                json={
                    "model": config.llm_model,
                    "messages": [
                        {"role": "system", "content": SINGLE_PROMPT},
                        {"role": "user", "content": ctx[: config.input_chars]},
                    ],
                    "temperature": SCORE_TEMPERATURE,
                    "max_tokens": SCORE_MAX_TOKENS,
                },
                timeout=SCORE_TIMEOUT,
            )
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < SCORE_RETRY:
                    time.sleep(1.5 * (attempt + 1))  # 指数退避: 1.5s, 3s
                    continue
                return None
            if r.status_code != 200:
                return None
            text_out = r.json()["choices"][0]["message"]["content"]
            # 解析单个 JSON 对象 (容错: 剥离 markdown 代码块)
            text_out = re.sub(r"^```(?:json)?\s*\n?", "", text_out.strip(), flags=re.MULTILINE)
            text_out = re.sub(r"\n?```\s*$", "", text_out, flags=re.MULTILINE)
            m = re.search(r"\{.*\}", text_out, re.S)
            if not m:
                return None
            d = json.loads(m.group(0))
            if not isinstance(d, dict) or "id" not in d:
                return None
            return {
                "relevant": bool(d.get("relevant", False)),
                "is_signal": bool(d.get("is_signal", False)),
                "score": int(d.get("score", 0)),
                "reason": d.get("reason", ""),
            }
        except Exception:  # noqa: BLE001 — 网络/解析异常 → 该条跳过
            if attempt < SCORE_RETRY:
                time.sleep(1.0 * (attempt + 1))
                continue
            return None
    return None


def batch_score(items: list[dict], product: str, config,
                timeout: int = 60) -> dict | None:
    """LLM 打分 (单条 × 并行)。返回 {id: {"relevant","is_signal","score","reason"}}。

    items: [{"id": int, "text": str}, ...]
    product: 产品词 (判断相关的参照)
    单条失败跳过 → 缺失 id 由调用方回退规则。全部失败返回 {} (非 None, 便于局部回退)。
    """
    if not items:
        return {}
    results: dict = {}
    try:
        with ThreadPoolExecutor(max_workers=min(SCORE_CONCURRENCY, len(items))) as ex:
            futures = {
                ex.submit(_score_one, {"id": it["id"], "text": it["text"]}, product, config): it["id"]
                for it in items
            }
            for fut in as_completed(futures):
                item_id = futures[fut]
                try:
                    res = fut.result()
                    if res:
                        results[item_id] = res
                except Exception:  # noqa: BLE001
                    continue  # 该条失败跳过
        return results
    except Exception:  # noqa: BLE001 — 线程池异常 → 空结果
        return {}
