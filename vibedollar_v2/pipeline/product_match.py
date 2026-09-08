#!/usr/bin/env python3
"""V3 product_match 产品侧匹配打分 (M4, 2026-08-19 V3 方案 §4.2b)。

打分只在这里发生 (v3.1 决策):
  专属词表 active 词 → post_store FTS5 匹配 → 产品上下文打分 → lead_pool(sub_id)

流程:
  run_product_pipeline(sub_id, cfg):
    1. product_subs 读 product/sd_json (供需恒值)
    2. product_keywords 该产品 active 词 (稳态取词源)
    3. post_store FTS5 逐词匹配 → 合并去重 → score 排序截断 ≤40 (打分预算)
    4. batch_score (product + sd_json 上下文) → score≥20 → lead_pool 入池(sub_id)
"""
import json
from vibedollar_v2.pipeline.db import db_conn
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

SCORE_THRESHOLD = 20     # 入池门槛 (对齐 v2)
SCORE_BUDGET = 40        # 打分预算: 每产品每管线 ≤40 条 (v3.1 防风暴)
MATCH_LIMIT_PER_KW = 20  # 每词匹配上限 (合并去重后截断 40)
COMMENT_MATCH_LIMIT = 10  # 2026-08-21 评论级线索: 每词评论匹配上限


def _conn():
    conn = db_conn()
    # 2026-08-19: WAL + busy_timeout — 多进程 (mcp-server/v3-backend) 写冲突防护
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    # v5.0 (2026-08-20 用户定稿): 已评分排除 — 防重复打分 (sub_id+url 粒度,
    # 不同订阅同一帖子可重评: 评分上下文 = 产品描述+供需, 订阅级正确)
    conn.execute("""CREATE TABLE IF NOT EXISTS scored_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL,
        url TEXT NOT NULL,
        score INTEGER DEFAULT 0,
        scored_at TEXT DEFAULT '',
        UNIQUE(sub_id, url))""")
    conn.commit()
    return conn


def _sub_info(sub_id: int) -> dict | None:
    """订阅信息: product / product_en / api_key / sd_json (供需恒值)。"""
    c = _conn()
    try:
        row = c.execute(
            "SELECT product, api_key, sd_json, status, product_en FROM product_subs WHERE id=?",
            (sub_id,)).fetchone()
        if not row:
            return None
        sd = None
        if row[2]:
            try:
                sd = json.loads(row[2])
            except json.JSONDecodeError:
                sd = None
        return {"product": row[0], "api_key": row[1], "sd_json": sd, "status": row[3],
                "product_en": row[4] or ""}
    finally:
        c.close()


def sync_total_leads(sub_id: int) -> None:
    """同步订阅累计线索数 → product_subs.total_leads (2026-09-03 用户:
    累计恒 0 — product_match 入池后从不更新 total_leads; v3_scheduler
    每轮管线后调用, 幂等)."""
    try:
        c = _conn()
        try:
            total = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=?", (sub_id,)).fetchone()[0]
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            c.execute(
                "UPDATE product_subs SET total_leads=?, last_run_at=? WHERE id=?",
                (total, now, sub_id))
            c.commit()
        finally:
            c.close()
    except Exception as e:  # noqa: BLE001
        print(f"[product_match] sync_total_leads sub={sub_id} 失败: {e}")


def _product_en(sub_id: int, product: str, cfg) -> str:
    """打分上下文 = 产品名 + product_en 描述 (2026-08-27 补: 英文产品也拼接描述)。

    原逻辑: 纯英文 → 直接返回产品名 (product_en 描述被忽略 — 打分无定位
    信息, Wisegrid 类误判根源)。现: product_en 有值 → "名称: 描述";
    中文名无描述 → 翻译兜底 (保持原行为)。
    """
    import re
    c = _conn()
    try:
        row = c.execute("SELECT product_en FROM product_subs WHERE id=?",
                        (sub_id,)).fetchone()
        desc = row[0] if (row and row[0]) else ""
    finally:
        c.close()
    if desc and desc.strip():
        # 字面引号污染 (2026-08-27 迁移事故 f34470b) 当空处理 — 否则拼出
        # "blurb: ''" 垃圾尾注入打分 (scorer-context-fix 2026-09-03)
        if desc.strip() in ("''", '"'):
            desc = ""
        else:
            # 描述已含产品名时避免 "Crisp: Crisp: ..." 重复
            if product.lower() in desc.lower()[:len(product) + 2]:
                return desc
            return f"{product}: {desc.strip()}"
    if not re.search(r"[\u4e00-\u9fff]", product):
        return product  # 纯英文/ASCII, 无描述, 无需翻译
    # 中文 → 翻译并缓存
    from pipeline.modules.hypothesis_generator import translate_product
    try:
        en = translate_product(product, cfg) or product
    except Exception:  # noqa: BLE001
        en = product
    c = _conn()
    try:
        c.execute("UPDATE product_subs SET product_en=? WHERE id=?", (en, sub_id))
        c.commit()
    finally:
        c.close()
    return en


def _product_id(sub_id: int) -> int | None:
    """订阅 → product_id (M7 后 product_subs.product_id 列已迁移回填)。"""
    c = _conn()
    try:
        row = c.execute("SELECT product_id FROM product_subs WHERE id=?",
                        (sub_id,)).fetchone()
        if not row or not row[0]:
            return None
        return row[0]
    finally:
        c.close()


def match_posts(product_id: int, kws: list[str], limit: int = SCORE_BUDGET,
                sub_id: int | None = None) -> list[dict]:
    """专属词表词 → post_store FTS5 逐词匹配 → 合并去重 → score 排序截断。

    v5.0 (2026-08-20 用户定稿): sub_id 给定时排除已评分帖子 (scored_posts),
    防每轮重复打分已评过的候选 (弱帖 <20 不入池 → 之前无限重评)。
    2026-09-06 (管线质量闭环 B): entity 词先 phrase (核心词相邻) 匹配 —
    防单高频词误召回 (355 实证: high+intent 分散即中 Airbender); phrase
    命中不足再用 loose (kw_query 2词 AND) 补足 — 保召回不缩水。
    """
    from vibedollar_v2.pipeline import post_store
    # 词类型映射 (entity 词 phrase 优先 — 客户语境名词短语应相邻出现)
    kw_types: dict[str, str] = {}
    try:
        c = _conn()
        try:
            for r in c.execute(
                "SELECT kw, kw_type FROM product_keywords WHERE product_id=? "
                "AND status IN ('active','monitor')", (product_id,)).fetchall():
                kw_types[r[0]] = r[1] or "tail"
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 类型读取失败 → 全 loose (兼容)
        pass
    seen: dict[str, dict] = {}
    scored: set[str] = set()
    if sub_id is not None:
        c = _conn()
        try:
            scored = {r[0] for r in c.execute(
                "SELECT url FROM scored_posts WHERE sub_id=?", (sub_id,)).fetchall()}
        finally:
            c.close()
    for kw in kws:
        # v2.1 (2026-09-08): 语义窗口匹配 — kw_query 位置截断撞句首修饰语
        # ("expensive nail salon"→"expensive nail" 全库0命中) → kw_query_windows
        # 产出滑动窗口, phrase 逐窗口汇总 (语义核心 nail salon/gel nail/press
        # on nails 任一有紧邻命中即入; 无早停 — title 分级排序在末尾裁决)。
        from vibedollar_v2.pipeline.kw_utils import kw_query_windows
        win_cands = kw_query_windows(kw)
        _phrase_found = 0
        # phrase 逐窗口 (entity/comment/tail 一律) — 紧邻命中 = 高精度召回层
        if kw_types.get(kw) in ("entity", "comment", "tail"):
            for _q in win_cands:
                for p in post_store.fts_match(_q, limit=MATCH_LIMIT_PER_KW,
                                              mode="phrase"):
                    pid = p["post_id"]
                    if pid in seen:
                        continue
                    if p.get("url") in scored:
                        continue  # 已评分 (含弱帖) → 跳过
                    p["kw"] = kw  # 来源词 (归因)
                    seen[pid] = p
                    _phrase_found += 1
        # 兜底: phrase 全窗口仍不足 → 逐窗口 loose AND 补足 (冷库/长尾),
        # 优先语义核心窗口 (win_cands 按语义排序在前) — 满 3 即停防噪声灌入
        if _phrase_found < 3:
            for _q in win_cands:
                for p in post_store.fts_match(_q, limit=MATCH_LIMIT_PER_KW):
                    pid = p["post_id"]
                    if pid in seen:
                        continue
                    if p.get("url") in scored:
                        continue  # 已评分 (含弱帖) → 跳过
                    p["kw"] = kw  # 来源词 (归因)
                    seen[pid] = p
                    _phrase_found += 1
                if _phrase_found >= 3:
                    break  # loose 已补足 → 停 (防弱窗口噪声灌入)
    # 2026-09-08 (P1-B 评分预算分级 — 用户裁决): title 命中 (核心短语词在
    # 标题 — 高信号层) 优先占打分预算; body-only (loose 放宽命中) 后补。
    # 实证: rejected 里 body-only 占 84-93% (噪音主源 — 词在正文任意位置
    # 分散共现即中, 如宠物帖 "early 20s"+"adopted"); delivered 里 title 命中
    # 占 38% (355) — 标题点题的候选命中率显著更高。原纯按 post_store.score
    # (红迪热度) 截断 → 高热度噪音帖挤占预算, 真需求帖 (标题点题) 被挤出。
    # 分级语义: 组内仍按热度排序 (行为平滑), title 组优先填满 limit,
    # 不足再由 body-only 组按热度补足 (召回不缩水 — 只改优先级不改总量)。
    # title 命中分级 (v2.1: 用语义窗口判 — 旧 kw_query 首2词对 "non dominant
    # hand nail painting" 判 "non dominant" 标题有无 → 失真)。任一语义核心
    # 窗口 (win 词 ≥3 字符) 全在标题 → title-hit 高信号层。
    from vibedollar_v2.pipeline.kw_utils import kw_query_windows

    def _tier_key(p: dict) -> tuple:
        wins = kw_query_windows(p.get("kw") or "")
        t = (p.get("title") or "").lower()
        hi = False
        for w in wins:
            ws = [x.lower() for x in w.split() if len(x) >= 3]
            if ws and all(x in t for x in ws):
                hi = True
                break
        return (1 if hi else 0, p.get("score") or 0)

    return sorted(seen.values(), key=_tier_key, reverse=True)[:limit]


def _lead_text(p: dict) -> str:
    # 2026-08-28: 打分输入护栏 — body 完整存 (40000) 但打分用前 8000
    # (相关性判断足够 + LLM 成本可控 — 完整正文用户领取时可见)
    return f"{p.get('title') or ''}\n{(p.get('body') or '')[:8000]}"


# ── 两步召回: 需求信号过滤 (2026-09-03 — 设计 two-stage-recruit-design) ──
# 召回层实体词保证"在谈论这类东西", 信号过滤保证"是潜在客户"。
# signal_lexicon = 通用需求动机词典 (零 LLM) — 门槛可调 (订阅 signal_min_weight)。
def _signal_min_weight(sub_id: int, default: int = 25) -> int:
    """订阅信号门槛 (product_subs.signal_min_weight — 0=不过滤/20=含求建议/
    25=默认强信号/35=最强两类)。读失败返回 default。"""
    try:
        c = _conn()
        try:
            r = c.execute(
                "SELECT signal_min_weight FROM product_subs WHERE id=?",
                (sub_id,)).fetchone()
            if r and r[0] is not None:
                return int(r[0])
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 列未建/读失败 → 默认
        pass
    return default


def _signal_annotate(posts: list[dict]) -> list[dict]:
    """对匹配帖做需求信号标注 (不再拦截 — 2026-09-06 管线质量闭环 C)。

    原 _signal_filter 用 signal_lexicon 通用词典做入池闸门 (≥25 分才放行) —
    实测失效: 通用词 (confused/frustrating/vs/how to) 任何帖子都命中, 泛帖
    照样入池 (344 rejected 帖 signal 命中 >100 分实据), 判真由评分引擎
    (消费方 key) 承担后 signal 拦截失去意义, 反而多入泛帖浪费评分调用。
    现职责 = 纯标注: 命中帖附带 signal (首个最强命中) — reason 可追溯
    ("候选（未预评分）· 信号: pain_point"), 不再丢弃任何帖。
    """
    try:
        from pipeline.signal_lexicon import match_signals
    except Exception:  # noqa: BLE001 — 词典不可用 → 直接返回 (标注可缺省)
        return posts
    for p in posts:
        try:
            text = f"{p.get('title') or ''}\n{(p.get('body') or '')[:4000]}"
            hits = match_signals(text)
            if hits:
                best = max(hits, key=lambda h: h.weight)
                p["signal"] = best.category
                p["signal_phrase"] = best.phrase
                p["signal_weight"] = best.weight
        except Exception:  # noqa: BLE001 — 单帖标注失败不影响入池
            continue
    return posts


def run_product_pipeline(sub_id: int, cfg=None) -> dict:
    """产品侧完整管线: 取词 → 匹配 → raw 入池 (score=0, 零 LLM)。返回统计。"""
    from vibedollar_v2.pipeline import word_pool
    t0 = time.time()
    info = _sub_info(sub_id)
    if not info or info["status"] != "active":
        return {"ok": False, "err": "sub not found/inactive", "sub_id": sub_id}

    pid = _product_id(sub_id)
    if pid is None:
        return {"ok": False, "err": "no product_id (M7 前需先建 products)", "sub_id": sub_id}

    # 1. 稳态取词源 (2026-09-07 F3 M1 通道分组 — 修复断点1):
    #    帖词组 (post_store FTS): entity+tail+competitor (两步召回实体词优先 —
    #    排序 monitor/命中 优先已保证); 无帖词回退全量 (迁移中旧订阅兼容)
    #    评论词组 (comment_store FTS): comment 类型 (原取词只 entity →
    #    comment 词从未进任何通道 — 345 全零实证)。两组各自 qc/hit 真实累积。
    kws = word_pool.get_product_kws(pid, limit=30, kw_type="post")
    if not kws:
        kws = word_pool.get_product_kws(pid, limit=30)
    comment_kws = word_pool.get_product_kws(pid, limit=15, kw_type="comment")
    if not kws and not comment_kws:
        # 2026-09-05 (P3 后端去 LLM): 空词表自愈已移除 — 服务端零 LLM。
        # 词表由消费方 (前端编排器 / skill agent / 营销无头 agent) 补 —
        # 用 vibe_keyword_add(source=auto) 写入后本管线自动开始匹配。
        # 空词 = 跳过本轮 (不生成词 — 不再调 word_initializer)。
        return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                "pooled": 0,
                "note": "词表空 — 等消费方编排器补词 (vibe_keyword_add source=auto) 后自动开始匹配",
                "t": round(time.time() - t0, 1)}

    # 2. FTS5 匹配 (打分预算 ≤40)
    # 2026-08-22: 竞品词开关 — enable_competitor_kw=0 → 排除 competitor 词
    try:
        _en = _conn()
        en = _en.execute(
            "SELECT enable_competitor_kw FROM product_subs WHERE id=?",
            (sub_id,)).fetchone()
        _en.close()
        if en is not None and en[0] == 0:
            _ct = _conn()
            comp_words = {r[0] for r in _ct.execute(
                "SELECT kw FROM product_keywords WHERE product_id=? AND kw_type='competitor'",
                (pid,)).fetchall()}
            _ct.close()
            kws = [k for k in kws if k not in comp_words]
    except Exception:
        pass  # 配置读取失败 → 全量匹配 (保守)
    posts = match_posts(pid, kws, limit=SCORE_BUDGET, sub_id=sub_id)
    # 2026-09-07 F3 (断点1 补修): posts 空不再提前 return — 统一走 _pool_raw,
    # 让帖词/评论词本轮观测 (qc+1, hit 按实) 全部落库; 否则零命中词 qc 恒 0,
    # retire_zero_hit (qc>=1) 永不触发。posts 空 → 空列表继续 (入池 0)。
    if not posts:
        posts = []
    # 2026-09-06 (管线质量闭环 C): signal 不再拦截 — 通用词典 (confused/vs/
    # how to) 任何帖子都命中, 入池闸门失效实据 (344 rejected signal>100 分);
    # 判真 = 评分引擎 (消费方 key)。现仅标注 signal 供 reason 追溯 —
    # 匹配命中即入池, 由评分层决定去留 (不再多进/漏进受词典误判影响)。
    posts = _signal_annotate(posts)

    # 3. 2026-09-05 (P3 后端去 LLM): 服务端零 LLM — 冷启动 batch_score 已移除。
    #    一律 raw 入池 (score=0, 用户/agent 引擎全评 — scoring_feedback 写回)。
    #    系统参考分不再生成 (vibe_submit_score 回传分是唯一评分来源)。
    #    _pool_raw 完整覆盖: scored_posts 去重 / record_top_kws / record_sub /
    #    record_kw / _match_comments 评论线索 — 与旧打分路径副作用等价。
    return _pool_raw(posts, pid, kws, comment_kws, sub_id, info, t0)


# ── 2026-09-05 (P3 后端去 LLM): 冷启动打分路径已移除 (batch_score 不再调用) ──
GRACE_SCORE_THRESHOLD = 3  # 保留常量 (文档/审计引用 — 判定语义已无调用方)


def _pool_raw(posts: list[dict], pid: int, kws: list[str],
              comment_kws: list[str], sub_id: int,
              info: dict, t0: float) -> dict:
    """交还模式: raw 入池 (不调系统 LLM, 用户评分定去留)。

    score=post_store.score (红迪热度) 排序; reason 标注"候选（未预评分）"
    让用户知道这是原始候选 (v3.1 决策 2); 写 scored_posts 防重复匹配;
    评论线索照常 (评论本来就 raw 模式, 与交还语义一致)。
    """
    c = _conn()
    pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    top_kws_pairs: list[tuple[str, str]] = []
    per_kw: dict[str, list[int]] = {}
    # A1: sub 反馈聚合 (交还路径同款 — 见主打分路径)
    per_sub_matched: dict[str, int] = {}
    per_sub_pooled: dict[str, int] = {}
    kw_type_map = {}
    try:
        kw_type_map = dict(c.execute(
            "SELECT kw, kw_type FROM product_keywords WHERE product_id=?", (pid,)).fetchall())
    except Exception:
        kw_type_map = {}
    try:
        for p in posts:
            sc = int(p.get("score") or 0)
            _kw = p.get("kw") or ""
            _psub = (p.get("sub") or "").lstrip("r/")
            if _psub:
                per_sub_matched[_psub] = per_sub_matched.get(_psub, 0) + 1
            if _kw:
                st = per_kw.setdefault(_kw, [0, 0])
                st[0] += 1
            # 防重: 与预打分同语义 — 已入池/已评分永不重入
            if p.get("url"):
                c.execute(
                    "INSERT OR IGNORE INTO scored_posts (sub_id, url, score, scored_at) "
                    "VALUES (?,?,?,?)",
                    (sub_id, p.get("url"), sc, now))
            _kwt = kw_type_map.get(_kw, "tail") or "tail"
            # 两步召回 (2026-09-03): reason 带需求信号 (可追溯)
            _reason = "候选（未预评分）"
            if p.get("signal"):
                _reason = f"候选（未预评分）· 信号: {p['signal']}"
            # 2026-09-08 (评分语义统一): raw 入池 score 置 0 — 该列唯一语义 =
            # 引擎回传分 (vibe_submit_score 写回), 未评=0; 不再存红迪热度
            # (热度排序由 post_store.score 承担 — 入池前已按热度排序)
            cur = c.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, title, body, subreddit, score, reason, intent, status, created_at, kw, kw_type) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, info["api_key"], p.get("url") or "", p.get("title") or "",
                 (p.get("body") or "")[:40000], p.get("sub") or "", 0, _reason, "unknown",
                 "new", now, _kw, _kwt))
            if cur.rowcount:
                pooled += 1
                top_kws_pairs.append((p.get("sub") or "", _kw))
                if _psub:
                    per_sub_pooled[_psub] = per_sub_pooled.get(_psub, 0) + 1
                if _kw:
                    per_kw[_kw][1] += 1
        c.commit()
    finally:
        c.close()
    from vibedollar_v2.pipeline.sub_system import record_top_kws
    for sub, kw in top_kws_pairs:
        record_top_kws(sub, kw)
    # A1: sub 反馈 (交还路径同款)
    try:
        from vibedollar_v2.pipeline.feedback import record_sub
        for _s, _m in per_sub_matched.items():
            record_sub(_s, hit=per_sub_pooled.get(_s, 0), pool_empty=False)
    except Exception:  # noqa: BLE001
        pass
    try:
        from vibedollar_v2.pipeline.feedback import record_kw
        # 2026-09-07 F3 (M1): 帖词观测 — 参与词全记 (含零命中, hit=per_kw)
        for kw in dict.fromkeys(list(per_kw.keys()) + [k for k in kws]):
            matched, n_pooled = per_kw.get(kw, (0, 0))
            # A'' (2026-08-29): 传 product_id=pid — 写 product_keywords 表现列
            record_kw(kw, "", matched, False, n_pooled, pid)
    except Exception:  # noqa: BLE001
        pass
    comments_pooled = _match_comments(pid, comment_kws, info, sub_id, comment_kws)
    if comments_pooled:
        pooled += comments_pooled
    return {"ok": True, "sub_id": sub_id, "kws": len(kws), "matched": len(posts),
            "scored": 0, "pooled": pooled, "mode": "raw",
            "comments_pooled": comments_pooled,
            "t": round(time.time() - t0, 1)}


def _match_comments(product_id: int, kws: list[str], info: dict, sub_id: int,
                    all_kws: list[str]) -> int:
    """评论线索匹配: 词表词 FTS 搜 comment_store → 直接入 lead_pool。

    url=permalink 天然唯一 (现有 UNIQUE(sub_id,url) 查重覆盖);
    comment_id 仅定位; title=评论正文截断 (评论即信号, 用户评分定去留)。
    2026-08-21 N1 修复: only_new 水位 — 已入池评论置 matched_at,
    后续轮次不再重复 FTS 匹配 (防每 30min 白跑)。
    2026-09-07 F3 (M1): 词源 = comment 类型词 (原误传帖词 kws → comment 词
    从未进评论通道); 每词观测 record_kw (qc+1, hit=匹配评论数) 落库 —
    评论词表现不再冻结 (retire_zero_hit 可判)。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.feedback import record_kw
    n_pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    seen_urls = set()
    try:
        c = post_store._conn()
        try:
            for kw in kws:
                try:
                    hits = post_store.fts_match_comments(kw, limit=COMMENT_MATCH_LIMIT,
                                                         only_new=True)
                except Exception:  # noqa: BLE001 — 单词搜索失败记 0 观测
                    hits = []
                # F3: 评论词观测 — qc+1, hit=匹配到的评论数 (本订阅未去重前)
                try:
                    record_kw(kw, "", len(hits), False, 0, product_id)
                except Exception:  # noqa: BLE001 — 单词观测失败不阻塞
                    pass
                for cm in hits:
                    url = cm.get("url") or ""
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    body = (cm.get("body") or "")[:120]
                    title = body if body else "comment"
                    cur = c.execute(
                        "INSERT OR IGNORE INTO lead_pool "
                        "(sub_id, api_key, url, title, body, subreddit, score, reason, intent, "
                        "status, created_at, kw, comment_id, kw_type) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sub_id, info["api_key"], url, title,
                         (cm.get("body") or "")[:40000], cm.get("sub") or "", 50,
                         f"评论线索 (词: {kw})", "medium", "new", now, kw,
                         cm.get("comment_id") or "", "comment"))
                    if cur.rowcount:
                        n_pooled += 1
                    # N1: 水位置位 (无论本订阅是否重复, 已匹配即标记 → 防全局白跑)
                    c.execute(
                        "UPDATE comment_store SET matched_at=? WHERE comment_id=? AND "
                        "matched_at=''", (now, cm.get("comment_id") or ""))
            c.commit()  # 2026-08-21: 缺 commit → close 回滚, 入池丢失
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 评论匹配失败不影响帖子主流程
        pass
    return n_pooled
