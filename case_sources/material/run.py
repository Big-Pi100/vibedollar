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
from case_sources.material import budget  # noqa: E402

MATERIALS_DIR = ROOT / "data" / "materials"


def _load_env() -> None:
    """加载生产/本地 .env (DEEPSEEK_API_KEY 等 — 直接跑 run.py 时评分可用)。

    2026-08-29 review 边界消除: 正常路径经 scheduler (已加载 .env) —
    直接跑 run.py 也需评分 key。KEY=VALUE 解析 — 不覆盖已有 env。
    """
    for base in (ROOT, Path("/opt/vibedollar")):
        f = base / ".env"
        if f.exists():
            try:
                for line in f.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and "=" in line and not line.startswith("#"):
                        k, _, v = line.partition("=")
                        os.environ.setdefault(k.strip(), v.strip().strip('"'))
            except OSError:
                pass


def _load_key(path: Path) -> str:
    """从 env 或文件读营销账号 key。"""
    key = os.getenv("VIBEDOLLAR_MKT_KEY", "")
    if key:
        return key
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    raise SystemExit("未找到 key: 设 VIBEDOLLAR_MKT_KEY 或传 --key")


def main() -> int:
    _load_env()  # DEEPSEEK_API_KEY 等 (直接跑 run.py 评分可用)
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
    ap.add_argument("--unsubscribe", type=int, default=0,
                    help="退订订阅 (滚动替换 — 数据足够后腾位, §2.3b)")
    ap.add_argument("--dry-run", action="store_true",
                    help="LLM 评分预览 (不提交 — 不消耗配额)")
    ap.add_argument("--product-desc", default="",
                    help="产品描述 (评分上下文 — 也可用 MATERIAL_PRODUCT_DESC env)")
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

    if args.unsubscribe:
        r = mc.unsubscribe(args.unsubscribe, key)
        ok = r.get("ok", False)
        print(f"{'✅' if ok else '⚠️'} 退订 sub{args.unsubscribe}: "
              f"{'成功' if ok else str(r)[:120]}")
        return 0 if ok else 1

    if args.sub:
        product_desc = args.product_desc or os.getenv("MATERIAL_PRODUCT_DESC", "")
        root = Path(args.out or MATERIALS_DIR)
        # #4 配额预算 (§2.3c): 评分量受 daily_budget 约束 (本地计数)
        bs = budget.budget_status(key, ROOT)
        if bs["remaining"] <= 0:
            print(f"⛔ 今日配额已用完 ({bs['used']}/{bs['daily_budget']}) — 停止")
            return 0
        # 领取 (免费 — 不扣配额) — include_pending 拿未评分 sent (解锁用)
        eff_limit = budget.claim_limit(key, args.limit, ROOT)
        claimed = mc.claim_leads(args.sub, eff_limit, key,
                                 include_pending=True)
        posts = claimed.get("posts", []) if isinstance(claimed, dict) else claimed
        pending = claimed.get("pending", []) if isinstance(claimed, dict) else []
        print(f"领取 {len(posts)} 候选 + {len(pending)} 待评分 (sub={args.sub}) "
              f"| 预算 {bs['used']}/{bs['daily_budget']}")
        if args.claim_only:
            out = root / str(args.sub)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"claimed_{time.strftime('%Y%m%d_%H%M')}.json").write_text(
                json.dumps(posts, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"已落盘: {out}")
            return 0
        # 先评 pending (解锁闸门 — 设计 §2.3b: 评分必须)
        if pending:
            pend_scores = _score_batch(pending, product_desc=product_desc,
                                       dry_run=args.dry_run)
            if args.dry_run:
                print(f"[dry-run] pending 评分预览 ({len(pend_scores)} 条): "
                      f"relevant={sum(1 for s in pend_scores if s.get('verdict')=='relevant')}")
            else:
                rp = mc.submit_score(pend_scores, key)
                print(f"pending 评分提交: passed={rp.get('passed')} "
                      f"rejected={rp.get('rejected')}")
                if rp.get("passed"):
                    budget.record_passed(key, rp["passed"], ROOT)
            # 评分后重领 (解锁的新候选)
            claimed2 = mc.claim_leads(args.sub, args.limit, key)
            if not posts:
                posts = claimed2
        if not posts:
            print("无候选 (池空或闸门锁定 — 需先评分解锁)")
            return 0
        # LLM 评分 (agent 自己 LLM — 判 relevant + 0-100 + reason)
        # dry_run: 评分不提交 (调试/预览 — 不消耗配额)
        scores = _score_batch(posts, product_desc=product_desc,
                              dry_run=args.dry_run)
        if args.dry_run:
            print(f"[dry-run] 评分预览 (不提交): "
                  f"relevant={sum(1 for s in scores if s.get('verdict')=='relevant')}"
                  f"/{len(scores)}")
            for s in scores[:5]:
                print(f"  - {s.get('id')} {s.get('verdict')} {s.get('score')} "
                      f"{str(s.get('reason'))[:60]}")
            return 0
        res = mc.submit_score(scores, key)
        print(f"评分回传: passed={res.get('passed')} rejected={res.get('rejected')} "
              f"errors={len(res.get('errors') or [])} quota={res.get('quota_used')}")
        # #4 配额预算: 累加 passed (relevant 计费量)
        if res.get("passed"):
            used = budget.record_passed(key, res["passed"], ROOT)
            print(f"预算累计: {used}/{budget.daily_budget()}")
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


def _score_batch(posts: list[dict], product_desc: str = "",
                 dry_run: bool = False) -> list[dict]:
    """LLM 评分 (DeepSeek — 复用生产 call_llm): 判 relevant + 0-100 + reason。

    读 title+body (完整判断 — 非只看 title); 产品描述作上下文。
    dry_run=True 时不调用 LLM (只落盘候选 — 调试/预览)。
    遵守 LLM 铁律: 不硬编码 max_tokens (config.max_tokens 默认);
    输入截断用 config.input_chars (64000) — 不手写切片。
    """
    if dry_run and not os.getenv("DEEPSEEK_API_KEY"):
        return [{"id": p.get("id"), "verdict": "irrelevant",
                 "score": 0, "reason": "dry-run 且无 DEEPSEEK_API_KEY — 未评分"}
                for p in posts]
    if not os.getenv("DEEPSEEK_API_KEY"):
        return [{"id": p.get("id"), "verdict": "irrelevant",
                 "score": 0, "reason": "无 DEEPSEEK_API_KEY — 未评分"}
                for p in posts]
    from pipeline.llm import call_llm
    from pipeline.config import Config

    cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT / "prompts")
    prompt = (
        "你是产品需求信号筛选器。根据产品描述，逐个判断每个 Reddit 帖子是否为"
        "【真需求信号】。\n"
        "真需求 = 帖主正在寻找/抱怨/询问与产品直接相关的问题（有采用或购买意图，"
        "如 'looking for', 'any tool that', 'we need', 'how do I'）。\n"
        "非真需求 = 成功故事 / 广告 / 招聘 / 与产品无关 / 泛泛行业讨论。\n"
        "只输出 JSON 数组，不要其他文字: "
        '[{"id": <帖子id>, "verdict": "relevant|irrelevant", "score": 0-100, '
        '"reason": "简短英文理由"}]'
    )
    ctx_lines = [f"产品描述: {product_desc}\n"]
    for p in posts:
        body = (p.get("body") or "").strip()
        ctx_lines.append(
            f"[id={p.get('id')}] title: {p.get('title')}\n"
            f"subreddit: {p.get('subreddit')}\n"
            f"body: {body[:1200]}\n---")
    try:
        resp = call_llm(prompt, "\n".join(ctx_lines), cfg)
        # call_llm 返回已解析 JSON (dict/list) — 或 {"error":...}/{"raw":...}
        if isinstance(resp, list):
            scores = resp
        elif isinstance(resp, dict) and not resp.get("error"):
            scores = (resp.get("scores") or resp.get("results")
                      or resp.get("data") or [])
        else:
            raise RuntimeError(str(resp)[:120])
        if not isinstance(scores, list):
            raise RuntimeError(f"LLM 返回非数组: {str(scores)[:120]}")
    except Exception as e:  # noqa: BLE001 — 评分失败保守 irrelevant
        print(f"⚠️ LLM 评分失败: {str(e)[:120]} — 保守 irrelevant")
        return [{"id": p.get("id"), "verdict": "irrelevant",
                 "score": 0, "reason": f"scoring error: {str(e)[:60]}"}
                for p in posts]
    # 对齐 posts 顺序 (LLM 可能漏/多)
    by_id = {s.get("id"): s for s in scores}
    return [{"id": p.get("id"),
             "verdict": by_id.get(p.get("id"), {}).get("verdict", "irrelevant"),
             "score": int(by_id.get(p.get("id"), {}).get("score", 0) or 0),
             "reason": by_id.get(p.get("id"), {}).get("reason", "")[:200]}
            for p in posts]


if __name__ == "__main__":
    raise SystemExit(main())
