#!/usr/bin/env python3
"""素材采集器 CLI — 订阅 → 领取 → LLM 评分 → 素材库落盘 (滚动替换)。

设计文档 §2.3b: 素材采集 = "收集足够 → 退订 → 换下个产品" 滚动模型。
评分必须执行 (走公网 MCP) — relevant 计费 (配额预算约束) + 回灌优化。

用法:
  python -m case_sources.material.run --key <key> --sub 277 --limit 20
  python -m case_sources.material.run --key <key> --subscribe "product desc"
  python -m case_sources.material.run --key <key> --list
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from case_sources.material.collector import MaterialCollector  # noqa: E402
from case_sources.material.ranking import rank_posts, RANK_CREATE  # noqa: E402

MATERIALS_DIR = ROOT / "data" / "materials"


def _load_key(path: Path) -> str:
    """从 env 或文件读营销账号 key。"""
    key = os.getenv("VIBEDOLLAR_MKT_KEY", "")
    if key:
        return key
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    raise SystemExit("未找到 key: 设 VIBEDOLLAR_MKT_KEY 或传 --key")


def main() -> int:
    ap = argparse.ArgumentParser(description="素材采集器 (MCP — 架构红线)")
    ap.add_argument("--key", default="", help="营销账号 api_key (默认读 env/文件)")
    ap.add_argument("--keyfile", default=str(ROOT / "data" / ".mkt_key"),
                    help="key 文件路径")
    ap.add_argument("--list", action="store_true", help="vibe_list_subs")
    ap.add_argument("--subscribe", default="", help="建立订阅 (完整描述 ≤4000)")
    ap.add_argument("--sub", type=int, default=0, help="订阅 id (领取/评分)")
    ap.add_argument("--limit", type=int, default=20, help="领取条数")
    ap.add_argument("--claim-only", action="store_true",
                    help="只领取落盘 (不评分 — 调试)")
    ap.add_argument("--out", default="", help="素材库输出目录 (默认 data/materials)")
    args = ap.parse_args()

    key = args.key or _load_key(Path(args.keyfile))
    mc = MaterialCollector(api_keys=[key])

    if args.list:
        subs = mc.list_subscriptions(key)
        print(json.dumps(subs, ensure_ascii=False, indent=1)[:3000])
        return 0

    if args.subscribe:
        sid = mc.subscribe(args.subscribe, key)
        print(f"✅ 订阅建立: subscription_id={sid}")
        return 0

    if args.sub:
        # 领取 (免费 — 不扣配额)
        posts = mc.claim_leads(args.sub, args.limit, key)
        print(f"领取 {len(posts)} 候选 (sub={args.sub})")
        if args.claim_only:
            out = Path(args.out or MATERIALS_DIR) / str(args.sub)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"claimed_{time.strftime('%Y%m%d_%H%M')}.json").write_text(
                json.dumps(posts, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"已落盘: {out}")
            return 0
        if not posts:
            print("无候选 (池空或闸门锁定 — 需先评分解锁)")
            return 0
        # LLM 评分 (agent 自己 LLM — 判 relevant + 0-100 + reason)
        # 注: 评分器可插拔 — 默认调用 _score_batch (本文件) — 生产可换 DeepSeek
        scores = _score_batch(posts)
        res = mc.submit_score(scores, key)
        print(f"评分回传: passed={res.get('passed')} rejected={res.get('rejected')} "
              f"errors={len(res.get('errors') or [])} quota={res.get('quota_used')}")
        # 素材库落盘 (相关帖 + 排名)
        relevant = [{"id": s["id"], "title": s.get("title"),
                     "url": s.get("url"), "body": (s.get("body") or "")[:2000],
                     "score": s.get("score"), "heat": s.get("heat", 0),
                     "comments": s.get("heat_comments", 0),
                     "subreddit": s.get("subreddit"), "kw": s.get("kw"),
                     "reason": s.get("reason")}
                    for s, p in zip(scores, posts)
                    if s.get("verdict") == "relevant"]
        ranked = rank_posts(relevant, RANK_CREATE)
        out = Path(args.out or MATERIALS_DIR) / str(args.sub)
        out.mkdir(parents=True, exist_ok=True)
        (out / "posts.json").write_text(
            json.dumps(ranked, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "meta.json").write_text(json.dumps({
            "sub_id": args.sub, "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "claimed": len(posts), "relevant": len(relevant),
            "quota_used": res.get("quota_used"), "source": "mcp",
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"素材库: {out}/ (relevant {len(relevant)} — 排名 RANK_CREATE)")
        return 0

    ap.print_help()
    return 1


def _score_batch(posts: list[dict]) -> list[dict]:
    """LLM 评分 (占位实现 — 判 relevant/irrelevant + 0-100 + reason)。

    生产: 替换为 DeepSeek/OpenAI 调用 (读 title+body 判产品相关性)。
    当前: 保守标记 irrelevant (不浪费配额) — 由后续 LLM 集成覆盖。
    """
    return [{"id": p.get("id"), "verdict": "irrelevant",
             "score": 0, "reason": "placeholder — LLM 评分器待集成"}
            for p in posts]


if __name__ == "__main__":
    raise SystemExit(main())
