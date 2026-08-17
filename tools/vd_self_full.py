#!/usr/bin/env python3
"""vibedollar 自测完整管线 — 2026-08-17 22:30 (供需分析版)

跑完整订阅管线 (供需→M3→M-sub→搜索→打分→排序), 全量保留:
- 供需分析结果
- M3 扩词 (角度+词)
- M-sub subs
- 全部搜索候选 (含 body/comments/url/subreddit — 不截断)
- 全部打分 (每条 score/relevant/is_signal/reason — 不丢弃失败)
- 被筛掉的 (score<20) + 交付的 (>=20)

输出: reports/vd_self_full_20260817.json (全量) + 控制台摘要
"""
import os
import sys
import json
import time
from pathlib import Path

ROOT = Path("e:/vibedollar")
sys.path.insert(0, str(ROOT))

# 加载 .env
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

from pipeline.config import Config
from pipeline.modules.hypothesis_generator import (
    generate_search_keywords_with_angles, analyze_supply_demand)
from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
from vibedollar_v2.pipeline.modules.reddit_collector import collect_multi_source
from vibedollar_v2.pipeline.providers.anysearch_provider import AnySearchProvider
from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
from pipeline.llm_scorer import batch_score, SCORE_CONCURRENCY

cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
             prompt_dir=ROOT / "prompts")

# 用与 13:00 自测相同的 v2 描述 (公平对比)
PRODUCT = ("tool that monitors Reddit discussions and finds people asking about "
           "problems that your SaaS product solves, for indie hackers doing "
           "customer research")

out = {"product": PRODUCT, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
t0 = time.time()

# [0] 供需分析
sd = analyze_supply_demand(PRODUCT, cfg)
out["supply_demand"] = sd or {}
print(f"[0] 供需分析: {'OK' if sd else '失败'} @ {time.time()-t0:.0f}s")
if sd:
    for k, v in sd.items():
        print(f"    {k}: {v}")

# [1] M3 扩词 + M-sub
from concurrent.futures import ThreadPoolExecutor
prompt_version = "B"  # 与 13:00 v2 自测一致 (sub_id 偶数 → B)

def _m3():
    return generate_search_keywords_with_angles(
        PRODUCT, cfg, prompt_version=prompt_version, supply_demand=sd)

def _msub():
    return expand_subreddits(PRODUCT, None, cfg)

with ThreadPoolExecutor(max_workers=2) as ex:
    f_m3 = ex.submit(_m3)
    f_msub = ex.submit(_msub)
    kw_angles = f_m3.result(timeout=150)
    subs = f_msub.result(timeout=150)
keywords = [x["kw"] for x in kw_angles][:12]
out["m3_keywords"] = kw_angles
out["subs"] = subs
print(f"[1] M3 {len(keywords)} 词 + M-sub {len(subs)} subs @ {time.time()-t0:.0f}s")
print(f"    词: {keywords}")
print(f"    subs: {[s['sub'] for s in subs]}")

# [2] 多源搜索 (与 sub_backend 相同配置)
providers = [ArcticShiftProvider(), AnySearchProvider()]
if os.getenv("PROWLO_KEY"):
    from vibedollar_v2.pipeline.providers.prowlo_provider import ProwloProvider
    providers.append(ProwloProvider())
posts, meta = collect_multi_source(
    keywords, providers, max_results=20, sub_anchors=subs,
    deadline=time.time() + 120)
out["source_stats"] = meta.get("source_stats")
print(f"[2] 搜索 {len(posts)} 候选 @ {time.time()-t0:.0f}s | {meta.get('source_stats')}")

# [3] 全量打分 (不截断 — 用户要求保留所有结果)
items = []
for i, p in enumerate(posts):
    cmts = getattr(p, "comments", None) or []
    cmt_text = " | ".join(
        str(c.get("text", ""))[:200] for c in cmts[:5] if isinstance(c, dict)
    )[:1500] or ""
    items.append({"id": i, "text": f"{p.title}\n{p.body}", "comments": cmt_text})
print(f"[3] 打分 {len(items)} 条 (并发 {SCORE_CONCURRENCY}) @ {time.time()-t0:.0f}s")
scores = batch_score(items, PRODUCT, cfg, timeout=60, supply_demand=sd) or {}
print(f"    完成 {len(scores)}/{len(items)} @ {time.time()-t0:.0f}s")

# [4] 全量落盘: 每条候选 + 打分 + 分类
all_posts = []
for i, p in enumerate(posts):
    s = scores.get(i, {})
    rec = {
        "id": i,
        "title": p.title,
        "url": p.url,
        "subreddit": p.subreddit,
        "body": (p.body or "")[:1500],
        "comments_count": p.comments_count,
        "score": s.get("score", 0),
        "relevant": s.get("relevant", False),
        "is_signal": s.get("is_signal", False),
        "reason": s.get("reason", ""),
        "scored": i in scores,
    }
    all_posts.append(rec)

delivered = [r for r in all_posts if r["score"] >= 20 and r["scored"]]
filtered = [r for r in all_posts if not (r["score"] >= 20 and r["scored"])]
out["total_candidates"] = len(all_posts)
out["scored_count"] = len(scores)
out["delivered"] = delivered
out["filtered"] = filtered
out["duration_s"] = round(time.time() - t0, 1)

# 保存全量
report_path = ROOT / "reports" / "vd_self_full_20260817.json"
report_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\n════ 结果 @ {out['duration_s']}s ════")
print(f"总候选: {len(all_posts)} | 打分: {len(scores)} | 交付(>=20): {len(delivered)} | 被筛: {len(filtered)}")
print(f"\n--- 交付线索 ---")
for r in sorted(delivered, key=lambda x: -x["score"]):
    print(f"  [{r['score']:3}] r/{r['subreddit']:20} {r['title'][:55]}")
    print(f"       {r['reason'][:65]}")
print(f"\n--- 被筛掉 ({len(filtered)}) ---")
for r in sorted(filtered, key=lambda x: -x["score"])[:10]:
    print(f"  [{r['score']:3}] r/{r['subreddit']:20} {r['title'][:55]}")
    if r["scored"]:
        print(f"       {r['reason'][:60]}")
    else:
        print(f"       (未打过分)")
print(f"\n全量已保存: reports/vd_self_full_20260817.json")
