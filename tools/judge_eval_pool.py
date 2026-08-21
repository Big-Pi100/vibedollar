#!/usr/bin/env python3
"""【废弃 · P3 2026-08-21】eval_pool 链路 — V3 纯 LLM 评分, 规则库无消费方。仅保留历史, 不接生产调度。eval_pool 样本 LLM 补判 (P2: 在线数据管道 — 训练集持续扩充)。

从 eval_pool 抽「未补判」样本 (llm_relevant IS NULL) → LLM 判断
(relevant + is_signal) → 写回。补判后的样本 = 训练 ground truth。

用法:
  python tools/judge_eval_pool.py --limit 200
  (需 DEEPSEEK_API_KEY; 在 VPS 上跑, 建议 cron 每日一次)
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm  # noqa: E402

DB_PATH = ROOT / "data" / "mcp_store.db"

LLM_PROMPT = """你是客户调研分析师。

给定一个产品/需求描述, 和一段 Reddit 帖子或评论,
判断: ① 文本是否与产品相关 ② 作者是否表达需求信号
(正在找方案 / 抱怨现有工具 / 想替换 / 有购买意愿)

输出严格 JSON:
{"relevant": true/false, "is_signal": true/false, "score": 0-100, "reason": "简短中文理由"}"""


def llm_eval(product: str, text: str, config: Config, timeout: int = 30) -> dict | None:
    ctx = f"product: {product}\ntext:\n{text[:1500]}"
    result = call_llm(LLM_PROMPT, ctx, config, timeout=timeout)
    if not isinstance(result, dict):
        return None
    try:
        return {
            "relevant": bool(result.get("relevant", False)),
            "is_signal": bool(result.get("is_signal", False)),
            "score": int(result.get("score", 0)),
            "reason": result.get("reason", ""),
        }
    except Exception:  # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200, help="本次补判条数上限")
    ap.add_argument("--llm-timeout", type=int, default=30)
    args = ap.parse_args()

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    cfg = Config(deepseek_key=key, prompt_dir=ROOT / "prompts")

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    # 抽未补判样本 (评论带 post_title 上下文)
    rows = conn.execute(
        "SELECT id, product, type, post_title, text_full FROM eval_pool "
        "WHERE llm_relevant IS NULL ORDER BY id LIMIT ?", (args.limit,)
    ).fetchall()
    print(f"① 未补判样本 {len(rows)} 条")
    if not rows:
        print("   (无待补判, 结束)")
        return

    t0 = time.time()
    n_ok = 0
    for rid, product, rtype, post_title, text_full in rows:
        if rtype == "comment":
            ctx_text = f"post: {(post_title or '')[:300]}\ncomment: {(text_full or '')[:1000]}"
        else:
            ctx_text = (text_full or "")[:1500]
        res = llm_eval(product or "", ctx_text, cfg, args.llm_timeout)
        if not res:
            print(f"  ⚠️ id={rid} LLM 失败, 跳过")
            time.sleep(1)
            continue
        conn.execute(
            "UPDATE eval_pool SET llm_relevant=?, llm_is_signal=?, llm_score=?, "
            "llm_reason=?, judged_ts=? WHERE id=?",
            (int(res["relevant"]), int(res["is_signal"]), res["score"],
             res["reason"][:200], time.strftime("%Y-%m-%dT%H:%M:%S"), rid))
        n_ok += 1
        if n_ok % 20 == 0:
            conn.commit()
            print(f"   进度 {n_ok}/{len(rows)} | 耗时 {time.time()-t0:.0f}s")
        time.sleep(0.2)

    conn.commit()
    conn.close()
    print(f"② 补判完成: {n_ok} 条 | 耗时 {time.time()-t0:.0f}s")
    # 汇总: 已补判总数 + 信号率
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    total = conn.execute("SELECT COUNT(*) FROM eval_pool WHERE llm_relevant IS NOT NULL").fetchone()[0]
    sig = conn.execute("SELECT COUNT(*) FROM eval_pool WHERE llm_is_signal=1").fetchone()[0]
    conn.close()
    print(f"   eval_pool 已补判 {total} 条 (is_signal 率 {sig/total*100:.0f}%)")


if __name__ == "__main__":
    main()
