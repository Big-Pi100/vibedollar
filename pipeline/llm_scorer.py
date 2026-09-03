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
# v3.5 (2026-08-17 用户方案): 供需三段判定 — 帖子是否有需求 → 产品供给能否满足 → 分数
# v3.6 (用户定调"放宽"): 命中标准 = ① 正文表达痛点需求 或 ② 作者属于目标人群画像
# 实测: 严格版漏掉 "How I got my first customers" / "Feedback Friday" (真目标人群但正文不表达痛点)
# v3.8 (2026-09-03 scorer-context-fix): 人群判定从静态示例 → 注入驱动 —
#   旧版"判定范围"示例写死为 SaaS 创业获客人群 (2026-08-17 dogfood 时代, 早于供需
#   注入设计), 消费硬件类产品 (目标用户不讨论产品, 只晒成果/问技巧/抱怨痛点) 被误杀。
#   新版: 目标人群 = 供需【需求侧】定义 (注入), 帖子不必提及产品; 场景内实际投入即命中。
#   实测 (2026-09-03): DIY 晒成果帖 0-15 → 70; SaaS 强信号保持; 弱边界随 demand_side 宽度。
SINGLE_PROMPT = """你是客户调研分析师。

给定一个产品的【供需结构】和一条 Reddit 帖子或评论, 按三段判定:

① 作者是否是目标人群? — 作者是否属于【需求侧】画像 (供需中定义的场景: 正被某类问题困扰 / 正为达成某事投入时间金钱精力的人), 或正文表达该需求 (抱怨/找方案/求推荐/描述问题)
② 产品的供给能否满足这个需求? — 作者的具体处境/需求是否正是产品服务的场景
③ 综合打分

判定范围 (目标人群 = 供需【需求侧】的定义, 与行业无关; 帖子不必提及产品):
- 命中: 正文表达需求侧痛点/求荐/抱怨 (以供需中"需求方痛点"为准, 如太贵/太费时/太难/太麻烦) ✅
- 命中: 作者属于需求侧人群 — 正在该场景实际投入 (晒成果/问技巧/分享经验/讨论方案, 即使不表达需求也是潜在客户) ✅
- 命中: 正文不表达, 但【评论区】出现目标人群/需求表达 ✅
- 不命中: 与需求侧场景完全无关的话题/人群 ❌
- 不命中: 场景外的泛泛讨论/方法论研究/纯娱乐 ❌
- 不命中: 超出需求侧限定范围的人 (如需求侧限定"已有产品/经营中", 则想法/调研阶段无投入者不命中) ❌

输出严格 JSON (单个对象, 无其他文本):
{"id": 1, "relevant": true, "is_signal": false, "score": 30, "reason": "简短理由"}

score 范围 0-100 (人群符合度为主, 需求明确度加成):
- 85-100: 需求侧场景明确 + 正文表达该场景痛点/求荐 (强潜在客户)
- 60-84: 属于需求侧人群且在该场景实际投入 (晒成果/问技巧/分享经验 — 潜在客户)
- 30-59: 场景沾边但不明确 (边界)
- 0-29: 无关 / 场景外 / 纯方法论 / 需求侧限定外的想法阶段
reason 一句话说明判定依据。"""


def _score_one(payload: dict, product: str, config, supply_demand: dict | None = None) -> dict | None:
    """单条打分 (可并行)。返回 {id, relevant, is_signal, score, reason} 或 None。

    payload: {"id": int, "text": str, "comments": str} — comments 为帖子评论摘要 (可选)
    supply_demand: 供需分析结果 {supply_side, demand_side, core_friction, demand_pain}
                   有则注入判定上下文 (无则用旧 product 描述)
    429/5xx → 指数退避重试 ×SCORE_RETRY; 其他异常返回 None (跳过)。
    """
    item_id = payload["id"]
    text = payload["text"]
    comments = payload.get("comments", "")
    if supply_demand:
        sd_ctx = (
            f"供给侧: {supply_demand.get('supply_side', '')}\n"
            f"需求侧: {supply_demand.get('demand_side', '')}\n"
            f"核心摩擦: {supply_demand.get('core_friction', '')}\n"
            f"需求方痛点: {supply_demand.get('demand_pain', '')}"
        )
        # 2026-08-28 缓存优化: 固定内容（产品描述+供需）拼入 system 前缀
        # → 同一订阅连续打分跨请求命中 DeepSeek context cache (¥0.02/1M)
        # 变量内容（帖子/评论）留在 user 段 — 前缀固定才可命中
        _sys = SINGLE_PROMPT + f"\n\n[产品与供需背景]\nproduct: {product}\n供需结构:\n{sd_ctx}"
        ctx = f"post: {text}"
    else:
        _sys = SINGLE_PROMPT + f"\n\n[产品背景]\nproduct: {product}"
        ctx = f"post: {text}"
    if comments:
        ctx += f"\n\ncomments: {comments[:1500]}"
    for attempt in range(SCORE_RETRY + 1):
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {config.deepseek_key}"},
                json={
                    "model": config.llm_model,
                    "messages": [
                        {"role": "system", "content": _sys},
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
            data = r.json()
            # 用量统计 (2026-08-20: 打分是最大 LLM 消耗源, 复用 pipeline.llm 统计)
            # 2026-08-21 Review H3 修复: 显式 caller — 线程内 inspect.stack 失真
            # (原: 恒归 _score_one, 成本归因粒度失效)
            try:
                from pipeline.llm import _record_usage
                _u = (data.get("usage") or {})
                _record_usage(config.llm_model, _u.get("prompt_tokens", 0),
                              _u.get("completion_tokens", 0),
                              caller=f"score:{product[:20]}",
                              cache_hit=_u.get("prompt_cache_hit_tokens", 0),
                              cache_miss=_u.get("prompt_cache_miss_tokens", 0))
            except Exception:  # noqa: BLE001 — 统计不影响打分
                pass
            text_out = data["choices"][0]["message"]["content"]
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
                timeout: int = 60,
                supply_demand: dict | None = None) -> dict | None:
    """LLM 打分 (单条 × 并行)。返回 {id: {"relevant","is_signal","score","reason"}}。

    items: [{"id": int, "text": str}, ...]
    product: 产品词 (判断相关的参照)
    supply_demand: 供需分析结果 (注入打分上下文 — 帖子需求 → 供给能否满足)
    v3.7 (23:00 用户方案): 打分后对失败条自动重试 1 轮 — 实测偶发失败 ~10%,
    失败条重打基本成功 (曾漏掉 95 分真客户)。
    """
    if not items:
        return {}
    results: dict = {}

    def _run_batch(batch_items: list[dict]) -> dict:
        out: dict = {}
        with ThreadPoolExecutor(max_workers=min(SCORE_CONCURRENCY, len(batch_items))) as ex:
            futures = {
                ex.submit(_score_one,
                          {"id": it["id"], "text": it["text"],
                           "comments": it.get("comments", "")},
                          product, config, supply_demand): it["id"]
                for it in batch_items
            }
            for fut in as_completed(futures):
                item_id = futures[fut]
                try:
                    res = fut.result()
                    if res:
                        out[item_id] = res
                except Exception:  # noqa: BLE001
                    continue  # 该条失败跳过
        return out

    try:
        results = _run_batch(items)
        # 失败条重试 1 轮 (只重打缺失 id)
        failed = [it for it in items if it["id"] not in results]
        if failed:
            results.update(_run_batch(failed))
        return results
    except Exception:  # noqa: BLE001 — 线程池异常 → 空结果
        return {}
