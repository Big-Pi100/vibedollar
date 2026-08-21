#!/usr/bin/env python3
"""M-sub: LLM subreddit 扩展 (vibedollar v2 新增, 方案 3.4)。

与 M3 扩词同构: 输入产品描述 → LLM 生成候选 subreddit → 实测标定体量 → 输出"小而相关"列表。

设计 (方案 v1.10 定稿):
- 输入: product 描述 (product 模式) 或 keywords 拼接 (keywords 模式, 非 r/xxx 词空格连接)
- 输出: 10 个 subreddit, 每个带 {sub, size, reason}
- 体量: 用 ArcticShift subreddits/search?subreddit_prefix=X 实测 subscribers
  (v1.6 实测: 正确参数是 subreddit_prefix, 返回 display_name + subscribers)
- 过滤: 只保留 <500k 的 sub (防 ArcticShift title 搜索 422); 大 sub 剔除
- 调用: 每 query 一次 (P0-2), 与词数无关
- 跳过: 所有输入词都带 r/xxx → 跳过 (P1-1)
"""

import json
import time
from pathlib import Path
from typing import Any

from pipeline.config import Config
from pipeline.llm import call_llm, load_prompt

MAX_SUBS = 10
SIZE_SMALL = 50_000      # <50k 小
SIZE_MEDIUM = 500_000    # 50k-500k 中; >500k 大 (剔除, 防 422)


def _load_config() -> Config:
    work_dir = Path(__file__).parent.parent.parent
    import os
    return Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
                  prompt_dir=work_dir / "prompts")


def _classify_size(subscribers: int) -> str:
    if subscribers < SIZE_SMALL:
        return "small"
    if subscribers < SIZE_MEDIUM:
        return "medium"
    return "large"


def _fetch_subscribers(sub_name: str) -> int | None:
    """ArcticShift subreddits/search 实测 subscribers (v1.6 参数: subreddit_prefix)。
    2026-08-21 Review M1 修复: limit=20 + 精确匹配 — 原 limit=1 时精确匹配失败
    返回 data[0] 体量 (前缀匹配的体量最多者, 可能非目标 sub) → M-sub 422 误判。
    无精确匹配 → 返回 None (调用方降级 LLM 猜测 size=unknown)。"""
    import urllib.parse
    import urllib.request
    url = ("https://arctic-shift.photon-reddit.com/api/subreddits/search"
           f"?subreddit_prefix={urllib.parse.quote(sub_name)}&limit=20&sort=desc&sort_type=subscribers")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
            for s in data.get("data", []):
                if str(s.get("display_name", "")).lower() == sub_name.lower():
                    return int(s.get("subscribers") or 0)
            # M1 修复: 无精确匹配 → None (降级), 不返回前缀匹配的 data[0] 体量
    except Exception:  # noqa: BLE001 — 标定失败返回 None, 走 LLM 猜测降级
        return None
    return None


def generate_subreddits(product: str, config: Config | None = None) -> list[dict]:
    """product → 10 个"小而相关"的 subreddit (带体量标定)。

    Returns:
        [{"sub": "selfhosted", "size": "medium", "subscribers": 473081, "reason": "..."}]
        体量标定失败 (API 挂) 时降级 LLM 猜测, size=unknown。
    """
    if config is None:
        config = _load_config()
    prompt = load_prompt("product_subs.md", config)
    if not prompt:
        return []

    ctx = f"task: find subreddits where people discuss needing/buying this\n\nproduct: {product}"
    result = call_llm(prompt, ctx, config, timeout=45)
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError(f"M-sub 扩展失败: {result.get('error') if isinstance(result, dict) else result}")

    candidates = result.get("subreddits") or []
    # v3.1: 体量标定并行 (8 subs 串行 HTTP 16-40s → 并行 ~4s)
    from concurrent.futures import ThreadPoolExecutor
    subs_data = []
    for c in candidates:
        sub = str(c.get("sub") or "").strip().lower().lstrip("r/")
        if sub and len(sub) >= 2:
            subs_data.append((sub, str(c.get("reason") or "")[:80]))
    if not subs_data:
        return []
    with ThreadPoolExecutor(max_workers=8) as ex:
        fetched = list(ex.map(lambda sd: (sd[0], sd[1], _fetch_subscribers(sd[0])), subs_data))
    out: list[dict] = []
    for sub, reason, subs in fetched:
        if subs is None:
            size = "unknown"
        else:
            size = _classify_size(subs)
            if size == "large":
                continue  # 大 sub 剔除 (防 422) — v1.10 体量过滤
        out.append({
            "sub": sub,
            "size": size,
            "subscribers": subs,
            "reason": reason,
        })
        if len(out) >= MAX_SUBS:
            break
    return out


def extract_r_anchor(keywords: list[str]) -> tuple[list[str], list[str]]:
    """从关键词提取 r/xxx 锚点 (P1-1: 全带才跳过 M-sub)。

    Returns: (提取的 sub 列表, 非 r/xxx 词列表)
    """
    import re
    subs, rest = [], []
    for kw in keywords:
        m = re.search(r"r/([A-Za-z0-9_]+)", kw)
        if m:
            subs.append(m.group(1).lower())
        else:
            rest.append(kw)
    return subs, rest


def expand_subreddits(product: str | None, keywords: list[str] | None,
                      config: Config | None = None) -> list[dict]:
    """统一入口: 兼容 product 模式与 keywords 模式 (方案 3.1)。

    - product 模式: 直接用 product 描述
    - keywords 模式: 提取 r/xxx → 全带跳过; 否则非 r/xxx 词拼接作输入
    """
    r_subs, rest = [], []
    if keywords:
        r_subs, rest = extract_r_anchor(keywords)
    # P1-1: 所有词带 r/xxx → 跳过 M-sub
    if keywords and rest == [] and r_subs:
        return [{"sub": s, "size": "unknown", "subscribers": None, "reason": "用户显式锚点"}
                for s in r_subs[:MAX_SUBS]]
    # 输入: product 或 keywords 拼接
    if product and product.strip():
        inp = product.strip()
    elif rest:
        inp = " ".join(rest)
    else:
        return []
    subs = generate_subreddits(inp, config)
    # 合并用户显式锚点 (若有)
    seen = {s["sub"] for s in subs}
    for s in r_subs:
        if s not in seen:
            seen.add(s)
            subs.append({"sub": s, "size": "unknown", "subscribers": None,
                         "reason": "用户显式锚点"})
    return subs[:MAX_SUBS]


if __name__ == "__main__":
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import time as _t
    for p in ["photography studio booking software", "wiki for small teams"]:
        _t0 = _t.time()
        r = expand_subreddits(p, None)
        print(f"\n[{p}] {_t.time()-_t0:.0f}s → {len(r)} subs")
        for s in r:
            print(f"  r/{s['sub']:18} {s['size']:8} {s['subscribers'] or '-':>8} | {s['reason'][:40]}")
