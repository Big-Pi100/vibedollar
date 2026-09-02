#!/usr/bin/env python3
"""P1b 素材评分 mkt_scoring — [已退役 2026-09-02 用户定调] 领→评→交还。

退役原因: 判真独立服务 lead_judge_sync 承担领→评→交还 (唯一 MCP 领取/回传
入口 — pipeline_leads 落库) — 判真单点化后本脚本的 LLM 判真已废弃 + 候选
被 lead_judge_sync 先领空 (同功能双跑冲突 — C1 stage_2b 退役)。
保留文件 (应急手动跑 — 不挂任何调度 cron)。

流程 (动作机制 — 非开发项 — 机制已在底座):
  ① 遍历 mkt_01~10 active 订阅
  ② vibe_leads 领候选 (posts + pending — 含 body/heat/kw)
  ③ LLM 评分 (vibe_submit_score — verdict=relevant|irrelevant + score
     + reason — 素材评分 = LLM 语义判断 — vibedollar 式 — 非 D5 效果分)
  ④ 每订阅评分 ≥3 自动交还 (_pool_raw — 服务端机制 — 系统不再打分
     — 素材成本从 ¥85.98/日 收敛)
  ⑤ 巡检盯 mkt_scored_24h (领取>0 评分=0 → 告警 — 收敛前提缺失)

用法:
  python scripts/mkt_scoring.py [--dry-run] [--sub N]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
# VPS 防遮蔽 (2026-08-31): /opt/vibedollar/scripts/inspect.py (巡检副本) 与
# 标准库 inspect 同名 — typing/urllib 等内部 import inspect 会被遮蔽 (venv
# cron 下崩溃) — 脚本目录后置 → 标准库优先 (同目录模块仍在 path 末尾可用)
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# 营销账号 key — 与 repo 既有脚本同模式 (pg-review5 M2 已审查: key 真实有效/
# tier=pro — 硬编码=🟡已知项 — subscribe.py 已有 MKT_KEYS env 注入先例 — 收敛时统一)
MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]

SCORE_PROMPT = """你是产品需求信号评分器。根据产品描述，判断每个候选帖是否为【真需求信号】
(帖主正在寻找/抱怨/询问与产品直接相关的问题 — 有采用或购买意图)。
非真需求 = 成功故事/广告/招聘/与产品无关/泛泛行业讨论。
只输出 JSON 数组，不要其他文字:
[{"id": <lead_id>, "verdict": "relevant|irrelevant", "score": 0-100,
  "reason": "简短英文理由"}]"""


def _score_posts(product: str, leads: list[dict], dry_run: bool) -> list[dict]:
    """LLM 批量评分 → [{"id", "verdict", "score", "reason"}]。

    2026-08-31: call_llm 的 JSON 提取只返回第一个对象 (数组 fallback 被
    单对象匹配抢先 — 批量任务不适合) → 用 A2 同款独立文本通道
    (_llm_generate_text) + 自己解析数组 (不动核心 call_llm)。
    """
    if dry_run or not leads:
        return []
    import re as _re
    from email_drafter import _llm_generate_text, _get_deepseek_key
    _get_deepseek_key()  # 无 key 即报错 (不降级)
    lines = [f"产品: {product}\n"]
    for p in leads:
        lines.append(f"[id={p.get('id')}] title: {p.get('title')}\n"
                     f"subreddit: {p.get('subreddit')}\n"
                     f"body: {(p.get('body') or '')[:800]}\n---")
    text = _llm_generate_text(SCORE_PROMPT, "\n".join(lines), max_tokens=4000)
    # 解析: 剥离 markdown 代码块 → 从第一个 "[" 起 raw_decode 严格解析
    # (不用贪婪正则 — reason 含 "]" 或尾部解释文字会误截 — 2026-08-31 review)
    stripped = _re.sub(r"```(?:json)?", "", text)
    start = stripped.find("[")
    if start < 0:
        sys.exit(f"ERROR: P1b LLM 返回无 JSON 数组: {text[:100]} (不降级)")
    try:
        arr = json.JSONDecoder().raw_decode(stripped[start:])[0]
    except Exception as e:  # noqa: BLE001
        sys.exit(f"ERROR: P1b LLM 数组解析失败: {str(e)[:100]} (不降级)")
    if not isinstance(arr, list):
        sys.exit("ERROR: P1b LLM 返回非数组 JSON (不降级)")
    scores = []
    for j in arr:
        if not isinstance(j, dict) or j.get("id") is None:
            continue
        # verdict 归一化 (白名单 — LLM 大小写/变体)
        v = str(j.get("verdict", "")).lower()
        verdict = ("relevant" if (v.startswith("relevant") or v in ("yes", "true", "1"))
                   else "irrelevant")
        # score 防御: 提取数字 + 0-100 clamp (LLM 非数字/越界 → 不崩溃 — review)
        m = _re.search(r"\d+", str(j.get("score") or ""))
        score = max(0, min(100, int(m.group()))) if m else 0
        scores.append({"id": j["id"], "verdict": verdict,
                       "score": score,
                       "reason": str(j.get("reason") or "")[:200]})
    return scores


def main():
    ap = argparse.ArgumentParser(description="P1b 素材评分 — 领→评→交还")
    ap.add_argument("--dry-run", action="store_true", help="不评分不提交 (调试)")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id")
    args = ap.parse_args()

    from case_sources.material.collector import MaterialCollector
    mc = MaterialCollector(api_keys=MKT_KEYS)
    total_scored = 0
    total_claimed = 0
    fail_submits = 0
    for key in MKT_KEYS:
        try:
            subs = mc.list_subscriptions(key)
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:18]}... 订阅列表失败: {str(e)[:50]}")
            continue
        for s in subs:
            if s.get("status") != "active":
                continue
            sub_id = s.get("id")
            if args.sub and sub_id != args.sub:
                continue
            product = s.get("product", "")
            try:
                r = mc.claim_leads(sub_id, limit=10, key=key, include_pending=True)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠️ sub {sub_id} 领候选失败: {str(e)[:60]}")
                continue
            posts = (r.get("posts") if isinstance(r, dict) else None) or []
            pending = (r.get("pending") if isinstance(r, dict) else []) or []
            leads = posts + pending
            total_claimed += len(leads)
            print(f"=== sub {sub_id} ({key[:14]}...) 候选 {len(posts)} + pending {len(pending)}")
            if not leads:
                continue
            scores = _score_posts(product, leads, args.dry_run)
            if args.dry_run:
                print(f"  [dry-run] 共 {len(leads)} 条候选 — 不调 LLM 不提交 (仅查看领取)")
                continue
            if not scores:
                print(f"  ⚠️ 评分结果空 — 跳过 (不降级)")
                continue
            try:
                resp = mc.submit_score(scores, key=key)
                total_scored += len(scores)
                rel = sum(1 for x in scores if x.get("verdict") == "relevant")
                print(f"  ✅ 已提交评分 {len(scores)} 条 (relevant {rel}) — {str(resp)[:100]}")
            except Exception as e:  # noqa: BLE001
                print(f"  ❌ 提交评分失败: {str(e)[:60]}")
                fail_submits += 1
    print(f"\nP1b: 领取 {total_claimed} / 评分 {total_scored} / 提交失败 {fail_submits}"
          + (" (dry-run)" if args.dry_run else "")
          + " — 每订阅评分≥3 自动交还 (服务端机制 — 成本收敛)"
          + (" — ⚠️ 失败>0 巡检盯 mkt_scored_24h" if fail_submits else ""))


if __name__ == "__main__":
    main()
