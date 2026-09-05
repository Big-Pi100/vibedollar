#!/usr/bin/env python3
"""营销编排补词 mkt_keyword_seed — 营销无头舰队"订阅后编排 + 词表保活" (2026-09-05)。

背景 (P3 后端去 LLM 回归修复): P3 停了服务端 word_initializer 空词自愈 —
营销订阅 (vibedollar_mkt_*) 由 casebase_launcher/sub_operator 无头创建, 无
Web 编排器帮补词 → 词表空 → product_match 跳过 → 0 候选 → 营销获客断。
本模块 = 营销侧自备 LLM 初词生成 (营销专用 key — key 归属分治):
  ① 订阅入口 (sub_operator._subscribe_chain 调用): vibe_subscribe 成功 →
     seed_keywords(sub_id, product_desc, key) → LLM 生成 entity/tail 词 →
     vibe_keyword_add_batch(source=auto) 一次写入 (2026-09-06 A: 12 词 1 次
     调用 — 不逐词占限流窗; 原逐条 vibe_keyword_add 已弃用)
  ② 词表保活 (cron 日跑 / 存量回填): sweep_keywords(threshold) 扫营销订阅
     active 词 < threshold → 重种。P3 后无 word_initializer, 词表长期只减
     不增 (优化器停用劣词史证 313-328 段 0-4 词) — 定期扫补防归零断候选。
     (a) 存量回填 = 一次性 --sweep 全舰队执行 (2026-09-05);
     (b) 周期保活 = cron 08:30 日跑 --sweep (营销侧自维护 — 不进服务端)。

复用: email_drafter._get_deepseek_key (营销 key 优先) + requests 直调
  (与 lead_judge_sync 同模式 — 不依赖主产品 pipeline 模块)。
PG 环境: sweep 需读 product_subs/product_keywords — setdefault PG 模式 +
  常量 DSN 兜底 (lead_judge_sync 同模式 — cron 无 env 也能读)。

用法:
  python mkt_keyword_seed.py --sub 349 --product "Stackby: ..." [--key k]  # 单条
  python mkt_keyword_seed.py --sweep [--min-kw 5] [--dry-run] [--limit N]  # 保活/回填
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

# sweep 需读 PG (product_subs/product_keywords) — 默认 PG + DSN 兜底
# (lead_judge_sync 同模式 — cron 最小 env 下也能跑; 本地无 PG 时不跑 sweep)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
os.environ.setdefault(
    "VIBEDOLLAR_PG_DSN",
    "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar")

SEED_N = 12            # 初词数 (对齐旧 word_initializer 25 → 12 聚焦)
SEED_TIMEOUT = 60
SEED_RETRY = 2
SWEEP_MIN_KW = 5       # 词表保活阈值: active 词低于此 → 重种 (防衰减归零)
_SAME_KEY_GAP = 14     # 同 key 连续补种间隔 (pro 20 req/60s — 12 词+LLM≈13 调用)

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
    """单订阅补词: LLM 生成 → vibe_keyword_add_batch(source=auto) 一次写入。

    mc: MaterialCollector 实例 (复用 — 避免重复建连); None → 临时建。
    key: 营销 key (默认空 → collector 自选); 返回 {added, kws, err?}。
    2026-09-06 A: 12 词由逐条 vibe_keyword_add 改为 1 次 batch — 不逐个占
    账号限流窗 (pro 20 req/60s 下 12 逐条+LLM 也接近撞窗)。
    """
    if mc is None:
        from case_sources.material.collector import MaterialCollector
        mc = MaterialCollector(api_keys=[key] if key else [])
    kws = _llm_kws(product)
    if not kws:
        return {"added": 0, "kws": [], "err": "LLM 生成空 (网络/key?)"}
    if dry_run:
        return {"added": len(kws), "kws": [k["kw"] for k in kws], "err": ""}
    try:
        r = mc._call("vibe_keyword_add_batch",
                     {"subscription_id": int(sub_id), "keywords": kws,
                      "source": "auto"},
                     key=key)
        if isinstance(r, dict) and r.get("ok"):
            return {"added": int(r.get("added") or 0),
                    "kws": [k["kw"] for k in kws], "err": ""}
        err = (r or {}).get("error") if isinstance(r, dict) else ""
        return {"added": 0, "kws": [k["kw"] for k in kws],
                "err": err or "batch 返回异常"}
    except Exception as e:  # noqa: BLE001
        return {"added": 0, "kws": [k["kw"] for k in kws],
                "err": f"{type(e).__name__}: {str(e)[:80]}"}


def _subs_below_kw(threshold: int, limit: int | None = None) -> list[dict]:
    """营销订阅 (vibedollar_mkt_%, active, product_id 已挂) active 词 < 阈值。"""
    from vibedollar_v2.pipeline.db import db_conn
    pg = db_conn()
    try:
        cur = pg.execute(
            "SELECT s.id, s.api_key, s.product FROM product_subs s "
            "WHERE s.api_key LIKE 'vibedollar_mkt_%' AND s.status='active' "
            "AND s.product_id > 0 AND (SELECT COUNT(*) FROM product_keywords k "
            "WHERE k.product_id=s.product_id AND k.status='active') < ? "
            "ORDER BY s.id", (int(threshold),))
        rows = [dict(r) for r in (cur.fetchall() if cur else [])]
    finally:
        pg.close()
    if limit:
        rows = rows[:limit]
    return rows


def sweep_keywords(threshold: int = SWEEP_MIN_KW, dry_run: bool = False,
                   limit: int | None = None) -> dict:
    """词表保活扫描: 营销订阅 active 词 < threshold → 重种初词。

    一次性存量回填 (a) 与周期保活 (b) 共用此执行体。全走公网 MCP +
    营销 key (归属分治); 返回 {scanned, seeded, fails}。
    """
    rows = _subs_below_kw(threshold, limit)
    if not rows:
        return {"scanned": 0, "seeded": 0, "fails": [], "err": ""}
    keys = sorted({r["api_key"] for r in rows})
    from case_sources.material.collector import MaterialCollector
    mc = MaterialCollector(api_keys=keys)
    seeded, fails, prev_key = 0, [], None
    for r in rows:
        # 同 key 连续补种间隔 — 12 词+LLM ≈13 调用/key/次; pro 20 req/60s
        # → 同 key 背靠背会撞窗 (429 尾词丢) — 间隔 14s; 异 key 1s 即可
        if prev_key == r["api_key"]:
            time.sleep(_SAME_KEY_GAP)
        prev_key = r["api_key"]
        if dry_run:
            print(f"  [dry-run] 补种 sub {r['id']} ({str(r['product'])[:24]}…) 词<{threshold}")
            seeded += 1
            continue
        res = seed_keywords(int(r["id"]), str(r["product"]), key=r["api_key"], mc=mc)
        if res.get("added", 0) > 0:
            seeded += 1
            print(f"  🌱 补种 sub {r['id']} ({str(r['product'])[:24]}…): +{res['added']} 词")
        else:
            fails.append({"sub": r["id"], "err": res.get("err") or "0 added"})
            print(f"  ⚠️ 补种失败 sub {r['id']}: {res.get('err') or '0 added'}")
        time.sleep(1)
    return {"scanned": len(rows), "seeded": seeded, "fails": fails, "err": ""}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="营销补词/词表保活")
    ap.add_argument("--sub", type=int, default=0, help="单订阅补词 (需 --product)")
    ap.add_argument("--product", default="")
    ap.add_argument("--key", default="")
    ap.add_argument("--sweep", action="store_true", help="词表保活扫描补种")
    ap.add_argument("--min-kw", type=int, default=SWEEP_MIN_KW, help="保活阈值")
    ap.add_argument("--limit", type=int, default=None, help="最多补种 N 个 (调试)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.sweep:
        r = sweep_keywords(threshold=args.min_kw, dry_run=args.dry_run,
                           limit=args.limit)
        out = {k: v for k, v in r.items() if k != "fails"}
        print(json.dumps(out, ensure_ascii=False))
        if r["fails"]:
            print("fails: " + json.dumps(r["fails"], ensure_ascii=False))
    elif args.sub:
        if not args.product:
            ap.error("--sub 需配 --product")
        r = seed_keywords(args.sub, args.product, key=args.key,
                          dry_run=args.dry_run)
        print(json.dumps(r, ensure_ascii=False))
    else:
        ap.error("需 --sweep 或 --sub/--product")
