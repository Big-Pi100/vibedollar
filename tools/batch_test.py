#!/usr/bin/env python3
"""批处理上限测试 (P1 前置, 离线)。

对比 LLM 批打分在 batch=1/5/10/20 下的「跨 prompt 判定一致性」:
  - 判定一致性: 本次批打分判定 vs test_set 的 llm_is_signal (历史 LLM 判定)
    ※ 注意: 这是两次 LLM 判定的重合度, 不是对人工真值的正确率!
      只用于 batch 之间横向比较 (同 prompt 同温度, 唯一变量=批量大小)
  - 成本: token 消耗 (approx)
  - 速度: 每批耗时

结论 (2026-08-16 用户定调): batch 大小本身不影响判定 —
  真正影响的是「总长度」(长上下文 LLM 质量下降)。打包双约束:
  条数 ≤ 20 + 总字符 ≤ 10000, 动态取小。

用法:
  python tools/batch_test.py --batch 1,5,10,20 --limit 30
  (需 DEEPSEEK_API_KEY; 在 VPS 上跑 — test_set.json 在 data/)
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm  # noqa: E402

# v2.2 (2026-08-16 用户定调): 批处理上限 = 双约束
#   条数上限 20 (batch 大小本身不影响判定)
#   总字符上限 MAX_BATCH_CHARS (真正影响判定的是总长度 — 长上下文 LLM 质量下降)
#   打包时动态取小: 先按 20 条, 若累计字符超限则只取能容纳的条数
#   单条不截断 (用户 2026-08-16: 截断丢信号, 完整文本传入)
MAX_BATCH_ITEMS = 20
MAX_BATCH_CHARS = 10000  # 每批输入总字符上限

# 批打分 prompt: 输入 N 条文本, 输出 JSON 数组 (与主流程方案 3.1 一致)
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


def batch_llm_eval(items: list[dict], product: str, config: Config,
                   timeout: int = 60) -> list[dict] | None:
    """一次调用评估 N 条 (批打分)。返回与输入 id 对应的判定列表。

    注意: 不走 call_llm — 它只解析 {} 对象, 解析不了数组。
    批打分 LLM 返回 JSON 数组, 直接调 DeepSeek API 并自己解析。
    """
    import requests
    # 单条不截断 (用户定调: 截断丢信号) — 完整文本, 由调用方按总字符打包
    payload = [{"id": i, "text": it["text"]} for i, it in enumerate(items)]
    ctx = f"product: {product}\n\n{json.dumps(payload, ensure_ascii=False)}"
    try:
        r = requests.post(
            "https://api.deepseek.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.deepseek_key}"},
            json={
                "model": config.llm_model,
                "messages": [
                    {"role": "system", "content": BATCH_PROMPT},
                    {"role": "user", "content": ctx[: config.input_chars]},
                ],
                "temperature": 0.1,
                "max_tokens": config.max_tokens,
            },
            timeout=timeout,
        )
        text = r.json()["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001
        return None
    # 解析 JSON 数组 (容错: 剥离 markdown 代码块)
    import re
    text = re.sub(r"^```(?:json)?\s*\n?", "", text.strip(), flags=re.MULTILINE)
    text = re.sub(r"\n?```\s*$", "", text, flags=re.MULTILINE)
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return None
    try:
        arr = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    out_map = {}
    for d in arr:
        if isinstance(d, dict) and "id" in d:
            out_map[int(d["id"])] = d
    return [out_map.get(i) for i in range(len(items))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", default="1,5,10,20", help="逗号分隔的 batch 大小")
    ap.add_argument("--limit", type=int, default=30, help="测试样本数 (取 test_set 前 N)")
    ap.add_argument("--llm-timeout", type=int, default=90)
    args = ap.parse_args()

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    cfg = Config(deepseek_key=key, prompt_dir=ROOT / "prompts")

    # 加载 test_set (含 ground truth llm_is_signal)
    ts_path = ROOT / "data" / "test_set.json"
    if not ts_path.exists():
        print(f"❌ 测试集不存在: {ts_path}")
        sys.exit(1)
    ts = json.loads(ts_path.read_text(encoding="utf-8"))
    items = ts["items"][: args.limit]
    print(f"① 样本 {len(items)} 条 (来自 test_set, 含 ground truth)")

    batches = [int(b) for b in args.batch.split(",")]
    for bs in batches:
        if bs <= 0:
            print(f"  跳过无效 batch={bs}")
            continue
        # 逐批跑 — v2.2 双约束打包: 每批条数 ≤ min(bs, MAX_BATCH_ITEMS)
        # 且累计字符 ≤ MAX_BATCH_CHARS (超过则本批到此为止, 长文本自动降批)
        n_ok = 0
        agree = 0
        cost_tokens = 0
        t0 = time.time()
        i = 0
        n_batches = 0
        while i < len(items):
            chunk = []
            total_chars = 0
            while i < len(items) and len(chunk) < min(bs, MAX_BATCH_ITEMS):
                it = items[i]
                chars = len(it["text_full"]) if isinstance(it["text_full"], str) else 0
                if chunk and total_chars + chars > MAX_BATCH_CHARS:
                    break  # 总字符超限, 本批停止 (下批继续)
                chunk.append(it)
                total_chars += chars
                i += 1
            n_batches += 1
            # 用各条自己的 product (chunk 内可能不同 product — 用第一条的)
            prod = chunk[0].get("product", "")
            res = batch_llm_eval(
                [{"text": it["text_full"]} for it in chunk],
                prod, cfg, args.llm_timeout)
            if not res:
                print(f"  ⚠️ batch={bs} 块 {n_batches} 失败 ({len(chunk)}条/{total_chars}字)")
                continue
            for j, r in enumerate(res):
                if not r or "is_signal" not in r:
                    continue
                n_ok += 1
                idx = i - len(chunk) + j  # chunk 在 items 中的真实起点
                gt = bool(items[idx]["llm_is_signal"])
                if bool(r["is_signal"]) == gt:
                    agree += 1
            cost_tokens += total_chars // 4  # 近似 input token
            time.sleep(0.3)
        dt = time.time() - t0
        acc = agree / n_ok * 100 if n_ok else 0
        print(f"\n═══ batch={bs} ═══")
        print(f"  评估 {n_ok}/{len(items)} 条 | 判定一致性 {acc:.1f}% | 耗时 {dt:.0f}s | {n_batches} 批")
        print(f"  成本 (近似 input token): {cost_tokens:,}")

    print("\n🏁 对比完成 — 双约束(≤20条 + ≤10000字符)下, 判定一致性随 batch 变化")


if __name__ == "__main__":
    main()
