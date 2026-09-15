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
from vibedollar_v2.pipeline.db import db_conn, url_hash as _url_hash
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

SCORE_THRESHOLD = 20     # 入池门槛 (对齐 v2)
# 2026-09-08 (匹配不漏 — 用户裁决): 两层热度截断已取消 —
# SCORE_BUDGET / MATCH_LIMIT_PER_KW 弃用 (保留常量供历史注释/审计引用,
# match_posts 不再截断; 词命中全召回, 相关性归下游 LLM judge)。
SCORE_BUDGET = 40        # [弃用] 打分预算: 每产品每管线 ≤40 条 (v3.1 防风暴)
MATCH_LIMIT_PER_KW = 20  # [弃用] 每词匹配上限 (合并去重后截断 40)
COMMENT_MATCH_LIMIT = 10  # [弃用 2026-09-09] 评论级线索每词上限 — 已改全召回
                         # (limit=None, 水位制防重) — 见 _match_comments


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
    # 2026-09-15: 按产品的评论水位存这里 (KV 游标表)。幂等建表 ——
    # 不依赖 post_driven_match 是否先跑过 (它也在建同一张, 结构一致)。
    conn.execute("""CREATE TABLE IF NOT EXISTS pd_cursor (
        key TEXT PRIMARY KEY, value TEXT)""")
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


def match_posts(product_id: int, kws: list[str], limit: int | None = None,
                sub_id: int | None = None, subs: list[str] | None = None,
                ) -> list[dict]:
    """专属词表词 → post_store FTS 匹配 → 合并去重 (返回全部命中)。

    2026-09-08 (PG 原生收敛 — 用户裁决): **不手搓搜索层** —
      匹配直接用 agent 给的词 (kw_init 已约束 2-4 词名词短语) 走 PG 原生
      websearch_to_tsquery, 无窗口枚举/无领域锚/无 phrase-loose 分层。
      无热度截断 (LIMIT=None 全返回) — 匹配层使命 = 词命中的帖不漏;
      相关性判断完全归下游 LLM judge。排序由 fts_match 内 ts_rank 负责
      (FTS 相关性, 非红迪热度)。防重复: seen 跨词去重 + _pool_raw 的
      scored_posts / INSERT OR IGNORE (已入池帖永不再入)。
    2026-09-09 (v2.2 Q1 彻底锚点): subs = 订阅 sub 清单 — 只在该清单 sub
      语料内匹配 (WHERE LOWER(sub) IN (清单)); 全库扫描废弃。
    limit 参数保留兼容旧调用 (弃用 — 不再截断)。
    """
    from vibedollar_v2.pipeline import post_store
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
        # 词原文直接 websearch (agent 给的短名词短语 — 词表质量是 agent 职责,
        # 匹配层不再拆词兜底长场景句)。无 limit — 全部命中进 seen。
        # v2.2: subs 限定清单 (Q1 锚点) — 不传 subs 保持全库 (兼容旧调用)
        for p in post_store.fts_match(kw, subs=subs):
            pid = p["post_id"]
            if pid in seen:
                continue
            if p.get("url") in scored:
                continue  # 已评分 (含弱帖) → 跳过 (防重评, 非截断)
            p["kw"] = kw  # 来源词 (归因)
            seen[pid] = p
    # 全部 seen 帖交给 _pool_raw 入池 (INSERT OR IGNORE + scored_posts 防重,
    # 新帖才真入)。相关性由下游 judge 判。limit 参数弃用。
    return list(seen.values())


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

    # 0. v2.2 (Q1 彻底锚点 — docs/sub-anchor-search-redesign): 读订阅 sub 清单 —
    #    匹配只在清单 sub 语料内 (post_store 帖 + comment_store 评); 全库扫废弃。
    #    空清单 = agent 尚未定搜索面 → 跳过本轮 (等 vibe_sub_list_update)。
    c0 = _conn()
    try:
        subs = [norm_sub(r[0]) for r in c0.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id=?", (sub_id,)).fetchall()]
    finally:
        c0.close()
    if not subs:
        return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                "pooled": 0,
                "note": "sub 清单空 — v2.2 sub 锚点: 先用 vibe_sub_catalog 看候选, "
                        "vibe_sub_list_update 定清单后自动开始匹配 (清单 sub 的 "
                        "帖+评语料)",
                "t": round(time.time() - t0, 1)}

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

    # 2. FTS5 匹配 (2026-09-08: 无热度截断 — 词命中全召回, 不漏)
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
    posts = match_posts(pid, kws, sub_id=sub_id, subs=subs)   # limit 弃用 — 全召回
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
    return _pool_raw(posts, pid, kws, comment_kws, sub_id, info, t0, subs)


# ── 2026-09-05 (P3 后端去 LLM): 冷启动打分路径已移除 (batch_score 不再调用) ──
GRACE_SCORE_THRESHOLD = 3  # 保留常量 (文档/审计引用 — 判定语义已无调用方)


def _pool_raw(posts: list[dict], pid: int, kws: list[str],
              comment_kws: list[str], sub_id: int,
              info: dict, t0: float, subs: list[str] | None = None) -> dict:
    """交还模式: raw 入池 (不调系统 LLM, 用户评分定去留)。

    score=post_store.score (红迪热度) 排序; reason 标注"候选（未预评分）"
    让用户知道这是原始候选 (v3.1 决策 2); 写 scored_posts 防重复匹配;
    评论线索照常 (评论本来就 raw 模式, 与交还语义一致)。
    subs (v2.2 Q1): 清单 sub — 透传评论通道限定。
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
            _psub = norm_sub(p.get("sub"))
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
            # 2026-09-09 (f34470b 同款引号污染修复): comment_id 显式置 ''
            # — 帖行无评论 id, 走列默认会得到垃圾字面 (DEFAULT 被多重转义
            # 成 ''''::text) → is_comment 误判; 评论候选由 _match_comments
            # 显式写真 id。
            cur = c.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, url_hash, title, body, subreddit, score, reason, intent, status, created_at, kw, kw_type, comment_id, delivered_at, sent_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, info["api_key"], p.get("url") or "",
                 # C5 (§2.4.2): 唯一键改 (sub_id, url_hash) — 32 位 md5 替掉 url
                 # 全文索引 (68 MB + 67 MB 冗余副本 → 一个小索引)
                 _url_hash(p.get("url") or ""), p.get("title") or "",
                 # C5 (2026-09-11 §2.4.1): **未领候选(new)不存正文** —— 占 94% 行数 /
                 # 302 MB 且可从池重建; 领取时由 vibe_leads 按 post_id 从 post_store
                 # 附着一次 (sent/delivered 之后永久保留, 交付物不丢)。
                 "", p.get("sub") or "", 0, _reason, "unknown",
                 "new", now, _kw, _kwt, "",
                 # 2026-09-14 (§13.12 第 3 步: 不再依赖列默认值): delivered_at /
                 # sent_at 原先省略 → 吃到被多重转义污染的默认值 (实测 81,287 / 81,135
                 # 行写成 2 字节的 ''), 破坏"是否已交付/已发送"的判断。显式写空串。
                 "", ""))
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
    comments_pooled = _match_comments(pid, comment_kws, info, sub_id,
                                      comment_kws, subs=subs)
    if comments_pooled:
        pooled += comments_pooled
    return {"ok": True, "sub_id": sub_id, "kws": len(kws), "matched": len(posts),
            "scored": 0, "pooled": pooled, "mode": "raw",
            "comments_pooled": comments_pooled,
            "t": round(time.time() - t0, 1)}


def _match_comments(product_id: int, kws: list[str], info: dict, sub_id: int,
                    all_kws: list[str], subs: list[str] | None = None) -> int:
    """评论线索匹配: 词表词 FTS 搜 comment_store (订阅清单 sub 内) → 入 lead_pool。

    url=permalink 天然唯一 (现有 UNIQUE(sub_id,url) 查重覆盖);
    comment_id 仅定位; title=评论正文截断 (评论即信号, 用户评分定去留)。
    2026-08-21 N1 修复: only_new 水位 — 已入池评论置 matched_at,
    后续轮次不再重复 FTS 匹配 (防每 30min 白跑)。
    2026-09-15 (owner 决策, 替代 N1 的全局水位): **按 (product_id, sub_id) 的
    fetched_at 水位** —— N1 的 matched_at 是**全局**标记, 谁先搜到谁把评论吃掉,
    其他产品再也看不到 (实测: 已消费 570 条 + 正在被抢 1,769 条; 且 pid=206 的评论
    候选恒 0, 而它自己的词其实命中 192 条)。水位存 pd_cursor, 无需新表。
    实测一次性增量: 评论型候选 2,955 → 3,437 (**+482 / +16%**), 查询 <0.1s。
    2026-09-07 F3 (M1): 词源 = comment 类型词 (原误传帖词 kws → comment 词
    从未进评论通道); 每词观测 record_kw (qc+1, hit=匹配评论数) 落库 —
    评论词表现不再冻结 (retire_zero_hit 可判)。
    2026-09-09 (职责边界 — docs/backend-role-boundary-audit-fix-20260909.md):
    limit=None 全召回 — 评论命中与帖通道一致全交 agent (水位制防重已足够);
    去掉每词 ≤10 条截断 (排序无确定性, 截断集不可预测 = 隐式过滤)。
    2026-09-09 (v2.2 Q1 锚点): subs 限定清单 — 评论只在清单 sub 语料内匹配;
    评论通道当前仍由 comment 型词驱动 (词型限制取消待评论语料充实后放开 —
    §3.2 方向: 匹配语义与帖一致)。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.feedback import record_kw
    n_pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    seen_urls = set()
    try:
        c = post_store._conn()
        try:
            # 2026-09-15 (按产品水位, 替代全局 matched_at 闸门):
            #   key = (product_id, sub_id) —— **粒度必须是这个**: run_product_pipeline
            #   是**按订阅**跑的, 而评论词是**按产品**取的。若只按 product_id 存水位,
            #   同一产品的两个订阅会互相饿死 (A 订阅推进水位后, B 订阅 sub 范围内的
            #   那些评论再也搜不到 —— 与原全局闸门同一类错误, 只是上移了一层)。
            _wkey = f"comment_since:{product_id}:{sub_id}"
            _t_start = now          # 水位取**开始时刻** (见下方推进注释)
            _since = ""
            try:
                _wr = c.execute("SELECT value FROM pd_cursor WHERE key=?",
                                (_wkey,)).fetchone()
                _since = (_wr[0] or "") if _wr else ""
            except Exception:  # noqa: BLE001 — 读不到水位 → 退化为全量扫 (只会多不会漏)
                _since = ""
            for kw in kws:
                try:
                    # 2026-09-15: 闸门 = 本 (产品,订阅) 的 fetched_at 水位,
                    # 不再是全局 matched_at='' (后者让先搜到的产品独占评论)。
                    hits = post_store.fts_match_comments(kw, subs=subs,
                                                         limit=None,
                                                         since=_since)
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
                        "(sub_id, api_key, url, url_hash, title, body, subreddit, score, reason, intent, "
                        "status, created_at, kw, comment_id, kw_type, delivered_at, sent_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sub_id, info["api_key"], url, _url_hash(url), title,
                         # C5: 同帖候选 —— new 不存正文 (领取时按 comment_id 从
                         # comment_store 附着; title 已保留评论片段供列表展示)
                         "", cm.get("sub") or "", 0,
                         f"评论线索 (词: {kw})", "unknown", "new", now, kw,
                         cm.get("comment_id") or "", "comment",
                         "", ""))   # §13.12 第 3 步: delivered_at/sent_at 显式写
                    if cur.rowcount:
                        n_pooled += 1
                    # matched_at **保留写入, 但已不是闸门** —— 只作观测:
                    #   巡检的「命中水位非空」计数、docs/core/02 §4 的统计仍读它。
                    #   语义 = 首次被**任一**产品命中的时刻 (全局)。
                    #   闸门已改为上面的 per-(product,sub_id) fetched_at 水位。
                    c.execute(
                        "UPDATE comment_store SET matched_at=? WHERE comment_id=? AND "
                        "matched_at=''", (now, cm.get("comment_id") or ""))
            # 2026-09-15 水位推进: 用**本次开始时刻**(不是结束时刻) ——
            #   语义 = "fetched_at < _t_start 的评论本(产品,订阅)都已考虑过"。
            #   期间新入库的评论留到下轮 (at-least-once; INSERT OR IGNORE 兜重, 不会漏)。
            #   写失败只影响效率 (下轮重扫), 不影响正确性。
            try:
                c.execute(
                    "INSERT INTO pd_cursor (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (_wkey, _t_start))
            except Exception:  # noqa: BLE001
                pass
            c.commit()  # 2026-08-21: 缺 commit → close 回滚, 入池丢失
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 评论匹配失败不影响帖子主流程
        pass
    return n_pooled
