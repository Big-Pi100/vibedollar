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

2026-09-12 (owner 定调「营销端要与客户端对齐，不过营销端相当于自建 agent」):
  营销端不享有旁路 —— 它就是用自家 LLM 的 agent, 走**同一套工具/同一份台账/同一套判据**:
  ① 动作后追加 `vibe_opt_log` → 客户端台账 `optimize_events` (与 skill agent 同源,
     巡检 `opt` 段 / `vibe_sub_health.last_opt` / app 健康页都能看到营销动作);
  ② 补种前读 `vibe_sub_health` (客户端同一判据输入) → 写进 reason 供审计。
  按词变更此前已自动对齐 (同一 `vibe_keyword_add_batch` → `kw_change_log`)。
  详见 docs/marketing-client-alignment-and-kw-history-20260912.md。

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
if not os.environ.get("VIBEDOLLAR_PG_DSN"):
    raise SystemExit("缺少 VIBEDOLLAR_PG_DSN（不兜底）— 由 /opt/vibedollar/.env 提供")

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


def _health(mc, sub_id: int, key: str) -> dict | None:
    """A2 (2026-09-12 owner 定调「营销端与客户端对齐」): 读**客户端同一份**健康信号。

    营销自建 agent 的感知层必须与 skill agent 一致 —— 都读 `vibe_sub_health`
    (read 桶, 免费宽松), 而不是只看自造的词数阈值。读到的 `gap/stock/pooled_today/
    line` 会写进 `vibe_opt_log.reason`, 使"为什么补"可审计。
    读失败返回 None —— **绝不阻断补种** (感知失败不该让动作失败)。
    """
    try:
        r = mc._call("vibe_sub_health", {"subscription_id": int(sub_id)}, key=key)
        if isinstance(r, dict) and r.get("ok"):
            d = r.get("data") or {}
            return {k: d.get(k) for k in
                    ("gap", "gap_reason", "stock", "pooled_today", "line",
                     "collecting_ok", "delivered_month")}
    except Exception:  # noqa: BLE001 — 感知失败不阻断
        pass
    return None


def _log_opt(mc, sub_id: int, key: str, added: int, origin: str,
             health: dict | None = None) -> str:
    """A1 (2026-09-12 owner 定调): 营销动作写**客户端台账** `optimize_events`。

    对齐理由: 客户端 agent 的动作后必调 `vibe_opt_log`(按次决策叙事), 营销端此前
    只写自家 `decisions` 表(SQLite 营销库) → 客户端台账里没有足迹 → 巡检
    (`opt.starv` 已于 2026-09-15 删除 —— 服务端收缩为数据供应后该判据失效) `vibe_sub_health.last_opt`
    与 app 健康页也看不到营销动作。营销端 = 自建 agent, 就该走同一条链。

    返回错误串 ('' = 成功); 失败只记警告, **不阻断补种**。
    限流: 每次补种 = 2 次 write (batch + opt_log); 同 key 间隔 14s
    (_SAME_KEY_GAP) ≈ 8.6/60s, 仍在 pro 20/60s 的 write 桶内。
    """
    if added <= 0:
        return ""
    facts = ""
    if isinstance(health, dict):
        facts = (f"; health: gap={health.get('gap')}({health.get('gap_reason')})"
                 f" stock={health.get('stock')} pooled_today={health.get('pooled_today')}"
                 f" line={health.get('line')} delivered_month={health.get('delivered_month')}")
    reason = (f"营销{origin or '补词'}: +{added} 词 (营销自建 agent — 与客户端同工具"
              f"同台账){facts}")
    try:
        r = mc._call("vibe_opt_log", {
            "subscription_id": int(sub_id), "outcome": "expand",
            "reason": reason, "n_new_kw": int(added), "n_replaced": 0}, key=key)
        if isinstance(r, dict) and r.get("ok"):
            return ""
        return str((r or {}).get("error") or "opt_log 返回异常")[:80]
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {str(e)[:70]}"


def seed_keywords(sub_id: int, product: str, key: str = "",
                  mc=None, dry_run: bool = False, origin: str = "",
                  health: dict | None = None) -> dict:
    """单订阅补词: LLM 生成 → vibe_keyword_add_batch(source=auto) 一次写入。

    mc: MaterialCollector 实例 (复用 — 避免重复建连); None → 临时建。
    key: 营销 key (默认空 → collector 自选); 返回 {added, kws, err?, log_err?}。
    2026-09-06 A: 12 词由逐条 vibe_keyword_add 改为 1 次 batch — 不逐个占
    账号限流窗 (pro 20 req/60s 下 12 逐条+LLM 也接近撞窗)。
    2026-09-12 (owner 定调「营销端与客户端对齐」): 成功后追加 `vibe_opt_log`
    写客户端台账 (见 _log_opt) —— 与 skill agent 的动作记录同源。
    origin: 动作来源标签 (如 "初词(sub_operator)" / "保活(cron sweep)") → 进 reason。
    health: A2 感知结果 (vibe_sub_health.data) → 进 reason, 可审计。
    """
    if mc is None:
        from case_sources.material.collector import MaterialCollector
        mc = MaterialCollector(api_keys=[key] if key else [])
    kws = _llm_kws(product)
    if not kws:
        return {"added": 0, "kws": [], "err": "LLM 生成空 (网络/key?)", "log_err": ""}
    if dry_run:
        return {"added": len(kws), "kws": [k["kw"] for k in kws], "err": "",
                "log_err": ""}
    try:
        r = mc._call("vibe_keyword_add_batch",
                     {"subscription_id": int(sub_id), "keywords": kws,
                      "source": "auto"},
                     key=key)
        if isinstance(r, dict) and r.get("ok"):
            added = int(r.get("added") or 0)
            log_err = _log_opt(mc, sub_id, key, added, origin, health)
            return {"added": added,
                    "kws": [k["kw"] for k in kws], "err": "", "log_err": log_err}
        err = (r or {}).get("error") if isinstance(r, dict) else ""
        return {"added": 0, "kws": [k["kw"] for k in kws],
                "err": err or "batch 返回异常", "log_err": ""}
    except Exception as e:  # noqa: BLE001
        return {"added": 0, "kws": [k["kw"] for k in kws],
                "err": f"{type(e).__name__}: {str(e)[:80]}", "log_err": ""}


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
        # A2 (2026-09-12 owner 定调「营销端与客户端对齐」): 补种前读**客户端同一份**
        # 健康信号 (vibe_sub_health, read 桶免费) → 写进 optimize_events.reason
        _h = _health(mc, int(r["id"]), r["api_key"])
        res = seed_keywords(int(r["id"]), str(r["product"]), key=r["api_key"], mc=mc,
                            origin="保活(cron sweep)", health=_h)
        if res.get("added", 0) > 0:
            seeded += 1
            _htxt = (f" [health gap={_h.get('gap')} stock={_h.get('stock')}"
                     f" pooled={_h.get('pooled_today')}]") if _h else " [health 读取失败]"
            print(f"  🌱 补种 sub {r['id']} ({str(r['product'])[:24]}…): "
                  f"+{res['added']} 词{_htxt}")
            if res.get("log_err"):
                print(f"     ⚠️ 台账未记 optimize_events: {res['log_err']}")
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
        from case_sources.material.collector import MaterialCollector
        _mc = MaterialCollector(api_keys=[args.key] if args.key else [])
        _h = _health(_mc, args.sub, args.key)      # A2: 同客户端判据 (感知层对齐)
        r = seed_keywords(args.sub, args.product, key=args.key, mc=_mc,
                          dry_run=args.dry_run, origin="手动单条", health=_h)
        print(json.dumps(r, ensure_ascii=False))
    else:
        ap.error("需 --sweep 或 --sub/--product")
