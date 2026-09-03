#!/usr/bin/env python3
"""B3 订阅驱动补拉 (2026-09-03 用户定稿 — post-store-expansion §5.6.3)。

背景: product_match.run_product_pipeline 只匹配 post_store 已有内容 — 订阅
不触发 sub 发现/补拉。全行业客户 (帐篷/厨房/软件/蛋糕...) 的专属 sub 若从未
被拉过 → 词再好也 0 候选。B3 = 新订阅 → 产品描述 ↔ sub_catalog (全量注册表)
匹配 + M-sub LLM 补充 → 欠缺 sub 补拉 (先 7 天浅储备 — 命中高由 reserve_sync
8h 巡检升 90 天深储备)。

机制 (5.6.3 定稿 — 用户确认):
- 词法目录匹配为主: 产品描述实义词 (非预设行业词集) → sub_catalog
  display_name/public_description LOWER LIKE → 命中词数/活跃度排名
- M-sub LLM 补充: expand_subreddits (目录外候选 — 每订阅发现时一次)
- 补拉: 不在 sub_pull_state active/paused 的候选 → ensure_sub +
  立即 pull_sub (7 天窗口首拉 — tick_once 60s 增量接管后续)

触发: v3_scheduler 30min 段 run_for_new (每轮 ≤N 订阅 — sub_discovery_log
去重 — 每订阅发现一次; 存量订阅部署后逐轮消化)。

CLI: python -m vibedollar_v2.pipeline.sub_discovery --discover [--limit N]
"""
import json
import os
import time
from pathlib import Path

from vibedollar_v2.pipeline.db import db_conn

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

# 每订阅发现预算 (订阅时一次 — 容量实测调)
CATALOG_TOP = 15       # catalog 词法匹配候选上限
PULL_CAP = 10          # 每订阅最多补拉 sub 数 (防 Arctic 风暴)
DISCOVERY_DEFAULT_LIMIT = 2   # 调度每轮最多发现订阅数 (LLM ~45s/订阅)

# 词法提取停用词 (产品描述 → 实义词 — 不预设行业词 — 只去结构词)
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "for", "of", "to", "in", "on",
    "at", "with", "without", "that", "this", "these", "those", "is", "are",
    "was", "were", "be", "been", "being", "it", "its", "we", "our", "ours",
    "you", "your", "yours", "they", "their", "them", "he", "she", "his",
    "her", "hers", "by", "from", "as", "into", "over", "under", "between",
    "out", "up", "down", "off", "about", "which", "who", "whom", "what",
    "when", "where", "how", "why", "not", "no", "yes", "can", "could",
    "will", "would", "should", "may", "might", "must", "have", "has", "had",
    "do", "does", "did", "done", "get", "got", "make", "made", "use", "used",
    "using", "tool", "tools", "app", "apps", "platform", "service", "product",
    "products", "software", "new", "best", "top", "like", "just", "need",
    "needs", "help", "helps", "people", "business", "businesses", "company",
    "companies", "online", "work", "works", "start", "also", "one", "two",
    "way", "ways", "time", "times", "day", "days", "really", "etc",
}


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    init_tables(conn)
    return conn


def init_tables(conn=None) -> None:
    """幂等建表: sub_discovery_log — 每订阅发现一次 (30min 段去重)。"""
    own = conn is None
    c = conn or db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS sub_discovery_log (
        sub_id INTEGER PRIMARY KEY,
        n_candidates INTEGER DEFAULT 0,
        n_catalog INTEGER DEFAULT 0,
        n_llm INTEGER DEFAULT 0,
        n_pulled INTEGER DEFAULT 0,
        pulled TEXT DEFAULT '[]',      -- JSON: 补拉的 sub 列表
        err TEXT DEFAULT '',
        discovered_at TEXT)""")
    c.commit()
    if own:
        c.close()


def _extract_terms(text: str) -> list[str]:
    """产品描述 → 实义词 (B3 词法匹配输入 — 2026-09-03 用户定稿: 关键词
    不预设 — 从订阅产品描述提取 — 去结构停用词 + 过短词)。"""
    import re
    raw = re.findall(r"[a-z0-9_]+", (text or "").lower())
    out: list[str] = []
    for w in raw:
        if len(w) < 3 or w in STOPWORDS:
            continue
        # 品牌/专名高频噪音再过滤: 纯数字/常见域名段
        if w.isdigit():
            continue
        out.append(w)
    # 去重保序 (URL 域名段可能重复)
    seen: set[str] = set()
    uniq = [w for w in out if not (w in seen or seen.add(w))]
    return uniq[:12]


def _clean_desc(product: str, product_en: str) -> str:
    """desc 归一化 (2026-09-03 F3): product_en 存过垃圾字面量 (''
    — desc_fetch 早期写入产物 — VPS 实证 278/283 等 product_en=\"''\" 两字符)
    → 词法空 + LLM 收到空串返 0 — 静默空转。规则: product_en strip 后为空/
    垃圾字面量/过短 (<3) → 回落 product。"""
    pe = (product_en or "").strip()
    if pe and pe not in ("''", '""', "None", "null", "nan", "-") and len(pe) >= 3:
        return pe
    return (product or "").strip()


def _catalog_candidates(desc: str) -> list[dict]:
    """词法目录匹配 (注册表 — 5.6.3 主腿 — 非预设词 — 描述实义词)。
    sub 名保留 catalog 原 case (display_name — 与注册表/存量拉取一致 —
    防 LLM 小写变体重复入名单)。catalog 异常向上抛 (discover_one 记录)。"""
    from vibedollar_v2.pipeline import post_store
    terms = _extract_terms(desc)
    if not terms:
        return []
    hits = post_store.catalog_search(terms, limit=CATALOG_TOP)
    return [{"sub": str(h["sub"]).lstrip("r/"), "src": "catalog",
             "matched": h.get("matched", 0),
             "num_posts": h.get("num_posts", 0)} for h in hits]


def _lookup_monitor(sub: str, c) -> tuple[str | None, str | None]:
    """存量 sub_monitor 查找 (大小写不敏感 — 返回 (存量规范名, status))。
    F6 (2026-09-03): ORDER BY status 优先级 (active→paused→retired) — 原
    LIMIT 1 无排序 → 可能命中 retired 死变体 (看不到 active 真 case) →
    误复活死变体 (VPS 实证: 'saas' 死行 vs 'SaaS' active — discover 复活了
    'saas')。返回最健康行 → 补拉用其规范名 (防新变体 + 不打扰 active)。"""
    try:
        r = c.execute(
            "SELECT sub, status FROM sub_monitor WHERE LOWER(sub)=LOWER(?) "
            "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 "
            "ELSE 2 END, sub LIMIT 1", (sub,)).fetchone()
        if r:
            return str(r[0]), str(r[1])
    except Exception:  # noqa: BLE001 — 表未建 → 未注册
        pass
    return None, None


def discover_one(sub_id: int, cfg=None, pull: bool = True) -> dict:
    """单个订阅发现: catalog 词法 + M-sub LLM → 欠缺 sub ensure_sub + 7 天
    首拉 → sub_discovery_log 记档 (每订阅一次 — 30min 段重跑幂等)。"""
    t0 = time.time()
    c = _conn()
    try:
        row = c.execute(
            "SELECT product, product_en, status FROM product_subs WHERE id=?",
            (sub_id,)).fetchone()
        if not row:
            return {"sub_id": sub_id, "ok": False, "err": "no product_subs row"}
        product, product_en, status = row[0], row[1] or "", row[2]
        if status != "active":
            return {"sub_id": sub_id, "ok": False, "err": f"status={status}",
                    "note": "非 active — 跳过 (不记档 — 激活后可重发现)"}
    finally:
        c.close()
    desc = _clean_desc(product, product_en)  # F3: product_en 垃圾值归一化回落
    if not desc:
        return {"sub_id": sub_id, "ok": True, "note": "无描述 — 跳过",
                "err": "no desc"}

    # 1. 候选: catalog 词法 (主) + M-sub LLM (补) — 大小写不敏感合并去重
    # (catalog 原 case 优先 — LLM 小写变体不重复 — 防双拉同一 sub)
    # F3: leg 异常逐腿捕获记 err (原静默吞 — n_llm=0 无痕迹不可观测)
    leg_err: list[str] = []
    catalog_hits: list[dict] = []
    try:
        catalog_hits = _catalog_candidates(desc)
    except Exception as _ce:  # noqa: BLE001
        leg_err.append(f"catalog:{type(_ce).__name__}:{str(_ce)[:60]}")
    llm_hits: list[dict] = []
    if cfg is not None:
        try:
            from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
            subs = expand_subreddits(desc, None, cfg) or []
            llm_hits = [{"sub": str(s.get("sub") or "").lstrip("r/").lower(),
                         "src": "llm", "reason": str(s.get("reason") or "")[:60]}
                        for s in subs if s.get("sub")]
        except Exception as _le:  # noqa: BLE001 — LLM 腿失败记 err (不阻断词法主腿)
            leg_err.append(f"llm:{type(_le).__name__}:{str(_le)[:60]}")
    merged: dict[str, dict] = {}
    for cd in catalog_hits + llm_hits:
        s = cd["sub"]
        if not s:
            continue
        key = s.lower()
        if key in merged:
            continue
        merged[key] = cd
    candidates = list(merged.values())

    # 2. 欠缺判定 + 补拉 (先 7 天浅储备 — §5.6.3: 相关 sub 欠缺 → 补拉)
    pulled: list[str] = []
    n_pull_err = 0
    if pull and candidates:
        from vibedollar_v2.pipeline import post_store, sub_pull
        from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
            ArcticShiftProvider)
        prov = ArcticShiftProvider()
        c2 = _conn()
        try:
            for cand in candidates[:PULL_CAP]:
                s = cand["sub"]
                canon, st = _lookup_monitor(s, c2)
                if st in ("active", "paused"):
                    continue  # 已覆盖 (tick 持续拉 / 供给观察中 — 不打扰)
                pull_name = canon or s  # 存量名优先 (防变体)
                try:
                    sub_pull.ensure_sub(pull_name)  # retired/缺失 → active 1h
                    res = post_store.pull_sub(pull_name, prov,
                                              days=post_store.SHALLOW_WINDOW_DAYS)
                    if res.get("err") is None:
                        pulled.append(pull_name)
                    else:
                        n_pull_err += 1
                except Exception:  # noqa: BLE001 — 单 sub 补拉失败继续
                    n_pull_err += 1
        finally:
            c2.close()
    # 3. 记档 (每订阅一次 — 幂等 upsert) — F3: err 含 leg 失败 (可观测)
    _err_all = ";".join(leg_err)
    if n_pull_err:
        _err_all = (_err_all + "; " if _err_all else "") + f"pull_err={n_pull_err}"
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    c = _conn()
    try:
        c.execute(
            "INSERT INTO sub_discovery_log (sub_id, n_candidates, n_catalog, "
            "n_llm, n_pulled, pulled, err, discovered_at) "
            "VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(sub_id) DO UPDATE SET n_candidates=excluded."
            "n_candidates, n_catalog=excluded.n_catalog, n_llm=excluded.n_llm, "
            "n_pulled=excluded.n_pulled, pulled=excluded.pulled, "
            "err=excluded.err, discovered_at=excluded.discovered_at",
            (sub_id, len(candidates), len(catalog_hits), len(llm_hits),
             len(pulled), json.dumps(pulled, ensure_ascii=False),
             _err_all, now))
        c.commit()
    finally:
        c.close()
    return {"sub_id": sub_id, "ok": True, "n_candidates": len(candidates),
            "n_catalog": len(catalog_hits), "n_llm": len(llm_hits),
            "n_pulled": len(pulled), "pulled": pulled[:5], "err": _err_all,
            "t": round(time.time() - t0, 1)}


def run_for_new(limit: int = DISCOVERY_DEFAULT_LIMIT, cfg=None,
                pull: bool = True) -> dict:
    """30min 段入口: active 订阅中未发现 (无 sub_discovery_log) 的前 N 个 →
    逐个发现。返回统计 (每轮 ≤limit — 存量订阅多轮消化)。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT id FROM product_subs WHERE status='active' "
            "AND id NOT IN (SELECT sub_id FROM sub_discovery_log) "
            "ORDER BY id LIMIT ?", (int(limit),)).fetchall()
    finally:
        c.close()
    detail = [discover_one(int(r[0]), cfg=cfg, pull=pull) for r in rows]
    return {"checked": len(rows), "detail": detail,
            "pulled_total": sum(d.get("n_pulled", 0) for d in detail)}


if __name__ == "__main__":
    import sys
    if "--discover" in sys.argv:
        n = DISCOVERY_DEFAULT_LIMIT
        if "--limit" in sys.argv:
            n = int(sys.argv[sys.argv.index("--limit") + 1])
        print(json.dumps(run_for_new(limit=n), ensure_ascii=False, indent=1))
    else:
        print("用法: --discover [--limit N]  (单轮发现 N 个未发现订阅)")
