#!/usr/bin/env python3
"""营销 agent 模块 lead_judge_sync — vibedollar 自家营销舰队模拟真实 MCP agent (2026-09-03)。

设计 (用户定稿 — 替代 judge-sync-service-design 旧版"信任服务端判定"):
  营销舰队不是特殊通道, 是 vibedollar 的第一个真实 agent 客户 — 完整走产品主循环,
  交还同样适用, 不豁免:
    ① MCP vibe_leads 领取候选 (含 pending — 上次未评分先闭合解锁闸门)
    ② 判真 — 2026-09-05 (P3b 解耦): 营销自备 judge 实现 (本文件 _judge_one —
       不再 import 主产品 pipeline.llm_scorer — 主产品后端去 LLM 后该模块
       可能退役) + 营销专用 key (VIBEDOLLAR_MKT_DEEPSEEK_KEY — key 归属分治)
       对每条候选判真 → verdict/score/reason
    ③ MCP vibe_submit_score 交还 (relevant 计配额进交付 — 真实消耗;
       irrelevant 记反馈回灌 → 关联词降权 → 词表向真实需求收敛)
    ④ 仅把自己判 relevant 的行落 pipeline_leads 为营销证据
       (judge_source='agent' — 与 'server'(服务端预评) 区分 — 诚实可溯源)
  交还语义: 订阅方评分 ≥3 后服务端让位 (raw 入池) — agent 模块自评 raw 候选
  = 模拟真实用户接管判真, 非缺陷。raw 行 (reason 含"未预评分"/intent unknown)
  由本模块自己判真后决定去留 — 不再有任何 "raw 伪装成服务端判真" 的路径。

用法 (VPS cron — 稳定前每日 — C1 06:00 后):
  python scripts/lead_judge_sync.py [--dry-run] [--sub N] [--limit 20] [--sample 3]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
# VPS 防遮蔽 (2026-08-31): scripts/inspect.py 遮蔽标准库 — 脚本目录后置
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
os.environ.setdefault(
    "VIBEDOLLAR_PG_DSN",
    "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar")

# 营销账号 key — 与既有脚本同模式
MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
COMP_KEY = "vibedollar_comp_01_" + "m" * 24

AUDIT_DIR = os.path.join(os.path.dirname(_here), "data", "marketing", "audits")
if os.path.isdir("/opt/vibedollar"):
    AUDIT_DIR = "/opt/vibedollar/marketing/audits"

AGENT_JUDGE_THRESHOLD = 20  # 与主程序入池阈值一致: score>=20 → verdict=relevant


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _load_env() -> dict:
    env = {}
    for p in (os.path.join(ROOT, ".env"), "/opt/vibedollar/.env"):
        if os.path.exists(p):
            for line in open(p, encoding="utf-8").read().splitlines():
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip())
    return env


def _post_id_of(p: dict) -> str:
    """真实 Reddit id — 优先 url /comments/{id} — 无则空 (宁缺勿猜)。"""
    import re as _re
    u = str(p.get("url") or p.get("permalink") or "")
    m = _re.search(r"/comments/([a-z0-9]+)", u)
    return m.group(1) if m else str(p.get("post_id") or "")


def _intent_of(v) -> str:
    """intent 归一化: 服务端返回 intent 可能是 dict ({'level':'strong'}) —
    归一 level/intent; 字符串原样; 其他截断兜底。"""
    if isinstance(v, dict):
        return str(v.get("level") or v.get("intent") or "")[:20]
    s = str(v or "").strip()
    return s[:20]


def _track_of(key: str) -> str:
    if "comp_" in key:
        return "comp"
    if "mkt_09" in key or "mkt_10" in key:
        return "hot"
    return "cold"


def _agent_cfg():
    """判真 cfg (2026-09-05 P3b 解耦 — 营销专用 key 优先, 不再依赖产品默认)。

    key 优先级: env VIBEDOLLAR_MKT_DEEPSEEK_KEY (营销专用) > .env 同名
    > .env DEEPSEEK_API_KEY (产品默认 — 兼容回退)。配置营销专用 key 后
    营销判真与产品计费/默认 key 完全隔离 (key 归属分治 — 架构文档 §6)。
    """
    from pipeline.config import Config
    env = _load_env()
    mkt_key = env.get("VIBEDOLLAR_MKT_DEEPSEEK_KEY", "") or os.getenv("VIBEDOLLAR_MKT_DEEPSEEK_KEY", "")
    key = mkt_key or env.get("DEEPSEEK_API_KEY", "")
    return Config(deepseek_key=key,
                  prompt_dir=os.path.join(ROOT, "prompts"))


def _sub_ctx(sub_id: int) -> tuple[str, dict | None]:
    """vibedollar 主库产品上下文 (product 文本 + 4-key sd_json) — 判真注入。
    读失败降级: product 空 → None, sd None (judge 用领取的 product 文本)。"""
    try:
        from vibedollar_v2.pipeline.db import db_conn
        c = db_conn()
        try:
            row = c.execute(
                "SELECT product, sd_json FROM product_subs WHERE id=?",
                (sub_id,)).fetchone()
            if not row:
                return "", None
            sd = None
            if row[1]:
                try:
                    _d = json.loads(row[1])
                    if isinstance(_d, dict) and _d.get("demand_side"):
                        sd = _d
                except Exception:
                    sd = None
            return str(row[0] or ""), sd
        finally:
            c.close()
    except Exception:
        return "", None


def sync_sub(mc, key: str, sub_id: int, product: str,
             limit: int = 20, dry_run: bool = False) -> dict:
    """单订阅 agent 循环: 领取 → 判真(主程序代码) → 交还 → 自判 relevant 落库。"""
    import marketing_db
    try:
        r = mc.claim_leads(sub_id, limit=limit, key=key, include_pending=True)
    except Exception as e:  # noqa: BLE001
        return {"sub_id": sub_id, "ok": False, "err": str(e)[:80]}
    posts = (r.get("posts") if isinstance(r, dict) else None) or []
    pending = (r.get("pending") if isinstance(r, dict) else []) or []
    leads = posts + pending
    if not leads:
        return {"sub_id": sub_id, "ok": True, "claimed": 0, "note": "候选 0"}
    if dry_run:
        return {"sub_id": sub_id, "ok": True, "claimed": len(leads),
                "dry": True, "note": "不判真不落库不交还"}

    # 判真 (复用主程序打分代码 — 模拟真实 agent 自评)
    try:
        _sub_prod, _sd = _sub_ctx(sub_id)
        judge_product = _sub_prod or product
        _jd = _judge_leads(leads, judge_product, _agent_cfg(),
                           supply_demand=_sd)
    except Exception as e:  # noqa: BLE001 — 判真层异常 → 记 err (防主循环崩)
        return {"sub_id": sub_id, "ok": False,
                "claimed": len(leads), "err": f"判真异常: {str(e)[:80]}"}

    track = _track_of(key)
    mk = marketing_db.connect()
    try:
        stored = 0
        judged = 0
        # 先落库 (仅 agent 判 relevant 的证据) — 再交还
        for i, p in enumerate(leads):
            j = _jd.get(i)
            if not j:
                continue  # 判真失败 → 不落库不交还 (下轮 pending 重试)
            judged += 1
            if j["verdict"] != "relevant":
                continue
            pid = _post_id_of(p)
            if not pid:
                continue  # 无真实 Reddit id — 不落库
            dup = mk.execute(
                "SELECT 1 FROM pipeline_leads WHERE sub_id=? AND post_id=?",
                (sub_id, pid)).fetchone()
            if dup:
                continue  # 幂等
            mk.execute(
                "INSERT INTO pipeline_leads (sub_id, api_key, track, product, "
                "post_id, url, title, author, subreddit, body, score, reason, "
                "intent, kw, verdict, judge_source, status, claimed_at, "
                "consumer, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'agent','new','','',?,?)",
                (sub_id, key[:60], track, product[:300], pid,
                 str(p.get("url") or "")[:500],
                 str(p.get("title") or "")[:300],
                 str(p.get("author") or "")[:120],
                 str(p.get("subreddit") or "")[:120],
                 str(p.get("body") or "")[:4000],
                 int(j["score"]),
                 str(j["reason"])[:400],
                 _intent_of(p.get("intent")),
                 str(p.get("kw") or "")[:200],
                 "relevant", _now(), _now()))
            stored += 1
        mk.commit()
    finally:
        mk.close()

    # 交还 (MCP submit_score — relevant 计配额进交付 / irrelevant 反馈降权)
    closed = 0
    scores = []
    for i, p in enumerate(leads):
        j = _jd.get(i)
        if not j:
            continue
        lid = p.get("id")
        if lid is None:
            continue
        scores.append({"id": int(lid), "verdict": j["verdict"],
                       "score": j["score"], "reason": j["reason"]})
    if scores:
        try:
            resp = mc.submit_score(scores, key=key)
            closed = int(resp.get("passed") or 0) if isinstance(resp, dict) else len(scores)
        except Exception as e:  # noqa: BLE001
            return {"sub_id": sub_id, "ok": False,
                    "claimed": len(leads), "judged": judged, "stored": stored,
                    "err": f"交还失败: {str(e)[:60]}"}
    return {"sub_id": sub_id, "ok": True, "claimed": len(leads),
            "judged": judged, "stored": stored, "closed": closed}


# ── 判真实现 (2026-09-05 P3b 解耦: 营销自备 — 不再 import 主产品
#    pipeline.llm_scorer — 主产品后端去 LLM 后该模块可能退役, 营销判真
#    独立自含 — 用营销专用 key (_agent_cfg) — key 归属分治) ──
_JUDGE_SYS = (
    "你是 vibedollar 营销判真器。判断帖主是否为该产品的潜在客户："
    "作者正在该产品解决的问题域中挣扎/主动投入（抱怨痛点、求推荐、找方案、"
    "询问替代品）→ relevant。纯分享/故事/无相关意图/广告 → irrelevant。"
    "回复 ONLY JSON: {\"id\":0,\"score\":0-100,\"reason\":\"一句话\",\"is_signal\":true|false}"
)
_JUDGE_RETRY = 2
_JUDGE_TIMEOUT = 30


def _judge_one(payload: dict, product: str, cfg, supply_demand: dict | None = None) -> dict | None:
    """单条判真 (营销自含 — 直接调 deepseek, 不依赖主产品 pipeline 模块)。

    payload: {"id": int, "text": str} — 返回 {id, score, reason, is_signal} 或 None。
    """
    item_id = payload["id"]
    text = payload["text"]
    if supply_demand and any(supply_demand.get(k) for k in
                             ("supply_side", "demand_side", "core_friction", "demand_pain")):
        ctx_bg = (f"供给侧: {supply_demand.get('supply_side', '')}\n"
                  f"需求侧: {supply_demand.get('demand_side', '')}\n"
                  f"核心摩擦: {supply_demand.get('core_friction', '')}\n"
                  f"需求方痛点: {supply_demand.get('demand_pain', '')}")
        _sys = _JUDGE_SYS + f"\n\n[产品与供需背景]\nproduct: {product}\n{supply_demand.get('supply_side') and ctx_bg or ''}"
    else:
        _sys = _JUDGE_SYS + f"\n\n[产品背景]\nproduct: {product}"
    ctx = f"post: {text[:8000]}"
    for attempt in range(_JUDGE_RETRY + 1):
        try:
            import requests
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {cfg.deepseek_key}"},
                json={
                    "model": cfg.llm_model,
                    "messages": [
                        {"role": "system", "content": _sys},
                        {"role": "user", "content": ctx},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 2000,
                },
                timeout=_JUDGE_TIMEOUT,
            )
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < _JUDGE_RETRY:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return None
            if r.status_code != 200:
                return None
            data = r.json()
            out = data["choices"][0]["message"]["content"]
            import re as _re
            out = _re.sub(r"^```(?:json)?\s*\n?", "", out.strip(), flags=_re.MULTILINE)
            out = _re.sub(r"\n?```\s*$", "", out, flags=_re.MULTILINE)
            m = _re.search(r"\{.*\}", out, _re.S)
            if not m:
                return None
            d = json.loads(m.group(0))
            if not isinstance(d, dict):
                return None
            return {"id": item_id, "score": int(d.get("score") or 0),
                    "reason": str(d.get("reason") or "")[:300],
                    "is_signal": bool(d.get("is_signal"))}
        except Exception:  # noqa: BLE001 — 单条失败跳过 (下轮 pending 重试)
            if attempt < _JUDGE_RETRY:
                time.sleep(1.0 * (attempt + 1))
                continue
            return None
    return None


def _judge_leads(leads, product, cfg, supply_demand=None) -> dict[int, dict]:
    """判真封装 (sync_sub 调用): 营销自含 judge + 阈值 → verdict。"""
    items = [{"id": i,
              "text": f"{p.get('title') or ''}\n{(p.get('body') or '')[:8000]}"}
             for i, p in enumerate(leads)
             if (p.get('title') or p.get('body'))]
    if not items:
        return {}
    # 串行判真 (营销量小 — 每轮 ≤20; 免并发复杂度)
    res: dict[int, dict] = {}
    for it in items:
        s = _judge_one(it, product, cfg, supply_demand)
        if s is not None:
            res[it["id"]] = s
    out: dict[int, dict] = {}
    for it in items:
        s = res.get(it["id"])
        if s is None:
            continue  # 判真失败 → 跳过 (下轮 pending 重试)
        sc = int(s.get("score") or 0)
        out[it["id"]] = {
            "verdict": "relevant" if sc >= AGENT_JUDGE_THRESHOLD else "irrelevant",
            "score": sc,
            "reason": str(s.get("reason") or "")[:300],
            "is_signal": bool(s.get("is_signal")),
        }
    return out


def _sample_write(sub_id: int, product: str, n: int) -> str | None:
    """复核采样: 从 pipeline_leads (agent 判 relevant) 抽 N 条 → audits/ 标注文件。
    人工补 TRUE=relevant|irrelevant 后 a1_judge_audit --score 统计误杀率。"""
    import marketing_db
    os.makedirs(AUDIT_DIR, exist_ok=True)
    mk = marketing_db.connect()
    try:
        rows = mk.execute(
            "SELECT post_id, subreddit, title, body, score, judge_source "
            "FROM pipeline_leads WHERE sub_id=? AND verdict='relevant' "
            "AND created_at >= ? ORDER BY score DESC, id DESC LIMIT ?",
            (sub_id, time.strftime("%Y-%m-%d 00:00:00"), n)).fetchall()
    finally:
        mk.close()
    if not rows:
        return None
    fname = os.path.join(AUDIT_DIR, f"judge_{time.strftime('%Y%m%d')}_{sub_id}.md")
    lines = [f"# 判真复核标注表 (sub {sub_id} — {product[:30]} — "
             f"{time.strftime('%Y-%m-%d %H:%M')})",
             f"标注: 看 body 判帖主意图 — 找工具/求推荐/抱怨痛点 = relevant; "
             f"分享/故事/广告 = irrelevant。每行补 TRUE=relevant|irrelevant", ""]
    for r in rows:
        body = (r["body"] or "")[:200].replace("\n", " ")
        src = r["judge_source"] or "agent"
        lines.append(f"- [post={r['post_id']}] r/{r['subreddit']} — \"{r['title']}\"")
        lines.append(f"  body: {body}")
        lines.append(f"  {src}=relevant (score {r['score']}) → TRUE=______")
        lines.append("")
    with open(fname, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return fname


def _prune_audits(retain_days: int = 45) -> int:
    """P3 卫生: audits/ 无清理策略 — 每日文件累积 — 删 >retain_days 的 judge_*.md。"""
    import glob as _gl
    n = 0
    cutoff = time.time() - retain_days * 86400
    for f in _gl.glob(os.path.join(AUDIT_DIR, "judge_*.md")):
        try:
            if os.path.getmtime(f) < cutoff:
                os.remove(f)
                n += 1
        except Exception:  # noqa: BLE001
            pass
    if n:
        print(f"  audit 清理: 删 {n} 个过期标注文件 (> {retain_days} 天)")
    return n


def _log_err(sub_id: int, key: str, err: str) -> None:
    """失败留档 (营销 logs) — 判真同步失败订阅不再黑盒, 可回溯原因。"""
    try:
        log_dir = os.path.join(os.path.dirname(_here), "data", "marketing", "logs")
        if os.path.isdir("/opt/vibedollar"):
            log_dir = "/opt/vibedollar/marketing/logs"
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "judge_sync_err.log"), "a",
                  encoding="utf-8") as f:
            f.write(f"{_now()} sub={sub_id} key={str(key)[:18]}... err={err}\n")
    except Exception:  # noqa: BLE001 — 留档失败不影响主流程
        pass


def main() -> None:
    ap = argparse.ArgumentParser(
        description="营销 agent 模块 — 模拟真实 MCP agent: 领贴→判真(主程序)→交还→落库")
    ap.add_argument("--dry-run", action="store_true", help="只查看领取不判真不落库")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id")
    ap.add_argument("--limit", type=int, default=20, help="每订阅领取上限")
    ap.add_argument("--sample", type=int, default=3,
                    help="每订阅复核采样 N 条 (0=不采样)")
    args = ap.parse_args()

    from case_sources.material.collector import MaterialCollector
    import marketing_db
    marketing_db.init_db()
    mc = MaterialCollector(api_keys=MKT_KEYS + [COMP_KEY])
    _prune_audits()  # P3 卫生: audits/ 过期标注清理 (45 天)

    all_results = []
    tot = {"claimed": 0, "stored": 0, "closed": 0, "err": 0}
    for key in MKT_KEYS + [COMP_KEY]:
        try:
            subs = mc.list_subscriptions(key)
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:18]}... 订阅列表失败: {str(e)[:60]}")
            continue
        for s in subs:
            if s.get("status") != "active":
                continue
            sub_id = s.get("id")
            if args.sub and sub_id != args.sub:
                continue
            product = s.get("product", "")
            try:
                r = sync_sub(mc, key, sub_id, product,
                             limit=args.limit, dry_run=args.dry_run)
            except Exception as e:  # noqa: BLE001 — 单订阅异常不崩整轮
                r = {"sub_id": sub_id, "ok": False,
                     "claimed": 0, "err": f"异常: {str(e)[:80]}"}
            if not r.get("ok") and r.get("err"):
                _log_err(sub_id, key, r.get("err", ""))
            all_results.append(r)
            tot["claimed"] += r.get("claimed", 0)
            tot["stored"] += r.get("stored", 0)
            tot["closed"] += r.get("closed", 0)
            tot["err"] += 0 if r.get("ok") else 1
            flag = "✅" if r.get("ok") else "❌"
            note = (f"领 {r.get('claimed', 0)}"
                    + (f" 判 {r.get('judged', 0)}" if not args.dry_run else "")
                    + (f" 落 {r.get('stored', 0)}" if not args.dry_run else "")
                    + (f" 交还 {r.get('closed', 0)}" if not args.dry_run else ""))
            print(f"  {flag} sub {sub_id} ({key[:14]}...) {product[:24]}: {note}"
                  + (f" — {r.get('err', '')}" if not r.get("ok") else ""))
            # 复核采样 (本地数据 — 不干扰生产)
            if not args.dry_run and args.sample > 0 and r.get("ok"):
                f = _sample_write(sub_id, product, args.sample)
                if f:
                    print(f"      📋 复核采样 → {f}")

    # 记录 metrics judge_sync_daily — mkt_check 消费
    if not args.dry_run:
        mk = marketing_db.connect()
        try:
            metric = {"claimed": tot["claimed"], "stored": tot["stored"],
                      "closed": tot["closed"], "err_subs": tot["err"],
                      "ts": _now()}
            mk.execute(
                "INSERT INTO metrics (date, key, value, created_at) "
                "VALUES (?,?,?,?) ON CONFLICT(date, key) "
                "DO UPDATE SET value=excluded.value",
                (time.strftime("%Y-%m-%d"), "judge_sync_daily",
                 json.dumps(metric, ensure_ascii=False), _now()))
            mk.commit()
        finally:
            mk.close()

    print(f"\n判真同步: 订阅 {len(all_results)} | 领取 {tot['claimed']} "
          f"| 落库 {tot['stored']} | 交还 {tot['closed']} | 失败 {tot['err']}"
          + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
