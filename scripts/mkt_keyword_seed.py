#!/usr/bin/env python3
"""营销编排补词 mkt_keyword_seed — 营销无头舰队"订阅后编排" (2026-09-05)。

背景 (P3 后端去 LLM 回归修复): P3 停了服务端 word_initializer 空词自愈 —
营销订阅 (vibedollar_mkt_*) 由 casebase_launcher/sub_operator 无头创建, 无
Web 编排器帮补词 → 词表空 → product_match 跳过 → 0 候选 → 营销获客断。
本模块 = 营销侧自备 LLM 初词生成 (营销专用 key — key 归属分治):
  vibe_subscribe 成功 → mkt_keyword_seed(sub_id, product_desc, key)
  → LLM 生成 entity/tail 词 → vibe_keyword_add(source=auto) 批量

复用: email_drafter._get_deepseek_key (营销 key 优先) + requests 直调
  (与 lead_judge_sync 同模式 — 不依赖主产品 pipeline 模块)。

用法 (sub_operator 自动调用; 亦可独立调试):
  python mkt_keyword_seed.py --sub 349 --product "Stackby: ..." [--key vibedollar_mkt_01_...]
"""
import argparse
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

SEED_N = 12            # 初词数 (对齐旧 word_initializer 25 → 12 聚焦)
SEED_TIMEOUT = 60
SEED_RETRY = 2

_SEED_SYS = (
    "你是 Reddit 获客关键词研究员。基于产品描述, 生成目标客户在 Reddit 帖子里"
    "会用的搜索词 (长尾需求短语/实体词) — 目的是让 product_match 的 FTS 能命中"
    "真实需求帖 (帖主正挣扎/找方案/求推荐)。回复 ONLY JSON: "
    "{\"keywords\": [{\"kw\": \"...\", \"kw_type\": \"entity|tail|competitor|comment\"}]}"
    " — 8-14 个具体词, 用产品同语言 (英文产品用英文), 不要泛词。"
)


def _llm_kws(product: str) -> list[dict]:
    """营销自备 LLM 生成初词 (营销专用 key — email_drafter 通道)。"""
    from email_drafter import _get_deepseek_key
    key = _get_deepseek_key()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    import requests  # 延迟 import (site_kw_optimizer 同模式防遮蔽)
    for attempt in range(SEED_RETRY + 1):
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model,
                      "messages": [
                          {"role": "system", "content": _SEED_SYS},
                          {"role": "user", "content": f"product: {product[:2500]}"},
                      ],
                      "temperature": 0.2, "max_tokens": 1600},
                timeout=SEED_TIMEOUT)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < SEED_RETRY:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return []
            if r.status_code != 200:
                return []
            out = r.json()["choices"][0]["message"]["content"]
            out = re.sub(r"^```(?:json)?\s*\n?", "", out.strip(), flags=re.MULTILINE)
            out = re.sub(r"\n?```\s*$", "", out, flags=re.MULTILINE)
            m = re.search(r"\{.*\}", out, re.S)
            if not m:
                return []
            d = json.loads(m.group(0))
            kws = d.get("keywords") or d.get("kws") or d.get("words") or []
            out_list = []
            for k in kws:
                kw = str(k.get("kw") if isinstance(k, dict) else k or "").strip()
                if not kw or len(kw) > 120:
                    continue
                kt = (k.get("kw_type") if isinstance(k, dict) else "tail") or "tail"
                if kt not in ("entity", "tail", "competitor", "comment"):
                    kt = "tail"
                out_list.append({"kw": kw, "kw_type": kt})
            return out_list[:SEED_N]
        except Exception:  # noqa: BLE001
            if attempt < SEED_RETRY:
                time.sleep(1.0 * (attempt + 1))
                continue
            return []
    return []


def seed_keywords(sub_id: int, product: str, key: str = "",
                  mc=None, dry_run: bool = False) -> dict:
    """订阅后补词主入口: LLM 生成 → vibe_keyword_add(source=auto) 批量。

    mc: MaterialCollector 实例 (复用 — 避免重复建连); None → 临时建。
    key: 营销 key (默认空 → collector 自选); 返回 {added, kws, err?}。
    """
    if mc is None:
        from case_sources.material.collector import MaterialCollector
        mc = MaterialCollector(api_keys=[key] if key else [])
    kws = _llm_kws(product)
    if not kws:
        return {"added": 0, "kws": [], "err": "LLM 生成空 (网络/key?)"}
    added = 0
    for k in kws:
        if dry_run:
            added += 1
            continue
        try:
            r = mc._call("vibe_keyword_add",
                         {"subscription_id": int(sub_id), "kw": k["kw"],
                          "kw_type": k["kw_type"], "source": "auto"},
                         key=key)
            ok = bool(r and (r.get("ok") or (isinstance(r, dict) and r.get("result"))))
            if ok:
                added += 1
            time.sleep(0.5)  # 温和节流 (free 5/60s — 逐条避免撞窗)
        except Exception:  # noqa: BLE001 — 单词失败继续
            continue
    return {"added": added, "kws": [k["kw"] for k in kws], "err": ""}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub", type=int, required=True)
    ap.add_argument("--product", required=True)
    ap.add_argument("--key", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    r = seed_keywords(args.sub, args.product, key=args.key, dry_run=args.dry_run)
    print(json.dumps(r, ensure_ascii=False))
