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
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

SCORE_THRESHOLD = 20     # 入池门槛 (对齐 v2)
SCORE_BUDGET = 40        # 打分预算: 每产品每管线 ≤40 条 (v3.1 防风暴)
MATCH_LIMIT_PER_KW = 20  # 每词匹配上限 (合并去重后截断 40)
COMMENT_MATCH_LIMIT = 10  # 2026-08-21 评论级线索: 每词评论匹配上限


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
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
        # 2026-08-22: 词表词长短语 FTS5 匹配 0 (帖不含完整短语) →
        # 用核心短语匹配 (与词搜入库口径一致, 词搜/匹配闭环)
        from vibedollar_v2.pipeline.kw_utils import kw_query
        for p in post_store.fts_match(kw_query(kw), limit=MATCH_LIMIT_PER_KW):
            pid = p["post_id"]
            if pid in seen:
                continue
            if p.get("url") in scored:
                continue  # 已评分 (含弱帖) → 跳过
            p["kw"] = kw  # 来源词 (归因)
            seen[pid] = p
    return sorted(seen.values(), key=lambda x: x.get("score") or 0,
                  reverse=True)[:limit]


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


def _signal_filter(posts: list[dict], min_weight: int) -> list[dict]:
    """对匹配帖做需求信号过滤: 无命中或最大命中 weight < 门槛 → 丢弃。

    命中帖附带 signal (首个最强命中: 类别+短语) — 入池/打分 reason 可追溯。
    零 LLM (signal_lexicon 纯正则)。"""
    if min_weight <= 0:
        return posts  # 门槛 0 = 不过滤 (只实体召回)
    try:
        from pipeline.signal_lexicon import match_signals
    except Exception:  # noqa: BLE001 — 词典不可用 → 不过滤 (保守)
        return posts
    out = []
    for p in posts:
        text = f"{p.get('title') or ''}\n{(p.get('body') or '')[:4000]}"
        hits = match_signals(text)
        if not hits:
            continue
        best = max(hits, key=lambda h: h.weight)
        if best.weight < min_weight:
            continue
        p["signal"] = best.category
        p["signal_phrase"] = best.phrase
        p["signal_weight"] = best.weight
        out.append(p)
    return out


def run_product_pipeline(sub_id: int, cfg=None) -> dict:
    """产品侧完整管线: 取词 → 匹配 → 打分 → 入池。返回统计。"""
    from vibedollar_v2.pipeline import word_pool
    from pipeline.llm_scorer import batch_score  # v2 打分器 (根 pipeline/, 与 sub_backend 同源)
    t0 = time.time()
    info = _sub_info(sub_id)
    if not info or info["status"] != "active":
        return {"ok": False, "err": "sub not found/inactive", "sub_id": sub_id}

    pid = _product_id(sub_id)
    if pid is None:
        return {"ok": False, "err": "no product_id (M7 前需先建 products)", "sub_id": sub_id}

    # 1. 稳态取词源 = 专属词表 active 词 (两步召回 2026-09-03: 实体词优先 —
    #    召回层; 无 entity 词回退全部 (迁移中旧订阅兼容))
    # 2026-08-20 用户定稿: 匹配词数上限 12→30 (批量初始化 25 词全参与, 命中率提升)
    kws = word_pool.get_product_kws(pid, limit=30, kw_type="entity")
    if not kws:
        kws = word_pool.get_product_kws(pid, limit=30)
    if not kws:
        # 2026-08-20 Review P0 修复: 空词表自愈 — 自动初始化 25 词 (LLM 生成)
        # (原: 直接跳过 = 新订阅永远 0 候选, 获客链路断裂)
        try:
            from vibedollar_v2.pipeline import word_initializer
            init = word_initializer.init_product(pid, info["product"], cfg)
            if init.get("ok") and init.get("added", 0) > 0:
                kws = word_pool.get_product_kws(pid, limit=30, kw_type="entity") \
                    or word_pool.get_product_kws(pid, limit=30)
                return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                        "pooled": 0,
                        "note": f"实体词表自动初始化完成 ({init['added']} 词), 下轮开始匹配",
                        "t": round(time.time() - t0, 1)}
            return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                    "pooled": 0, "err": f"词表空, 自动初始化失败: {init.get('reason')}",
                    "t": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                    "pooled": 0, "err": f"词表空, 自动初始化异常: {e}", "t": round(time.time() - t0, 1)}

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
    if not posts:
        return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0,
                "pooled": 0, "t": round(time.time() - t0, 1)}
    # 两步召回 (2026-09-03): 实体词已召回"在谈这类东西"的帖 → 信号过滤
    # "是潜在客户" (需求动机 — signal_lexicon 通用词典, 门槛可调)
    _sig_min = _signal_min_weight(sub_id)
    _posts_before = len(posts)
    posts = _signal_filter(posts, _sig_min)
    if not posts:
        return {"ok": True, "sub_id": sub_id, "matched": len(posts),
                "scored": 0, "pooled": 0,
                "note": f"实体召回 {_posts_before} 帖, 信号过滤 (≥{_sig_min}) 后 0 — 候选非客户表达",
                "signal_min_weight": _sig_min,
                "t": round(time.time() - t0, 1)}

    # 3. 方案 C (2026-08-22 用户定稿, 见 investigation-scoring-path §6-C):
    #    评分历史 ≥ GRACE_SCORE_THRESHOLD → 交还用户 (raw 入池, 不调系统 LLM)
    #    冷启动 → 现有系统预打分 (用户拿到排序好的候选, 体验更优)
    #    语义: v3.1 决策 5 纯用户评分 — 用户评分定去留, 系统只做抽检 (audit_sample)
    if _has_user_scoring(sub_id):
        return _pool_raw(posts, pid, kws, sub_id, info, t0)

    # 4. 产品上下文打分 (product_en 英文 + sd_json 供需恒值) — V2→V3 切换: 中文需翻译
    product_for_score = _product_en(sub_id, info["product"], cfg)
    items = [{"id": i, "text": _lead_text(p), "comments": []}
             for i, p in enumerate(posts)]
    if cfg is None:
        from pipeline.config import Config
        cfg = Config(deepseek_key="", prompt_dir=ROOT / "prompts")
    scores = batch_score(items, product_for_score, cfg, timeout=60,
                         supply_demand=info["sd_json"]) or {}

    # 4. score≥20 → lead_pool 入池 (sub_id); 所有已评分 → scored_posts (去重)
    c = _conn()
    pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    top_kws_pairs: list[tuple[str, str]] = []  # M5: (sub, kw) 关联, 循环外统一记录
    per_kw: dict[str, list[int]] = {}  # E6: kw → [matched, pooled] 回填统计
    # 2026-09-02 (rereview A1): sub 反馈生产写入 — 按帖 sub 聚合入池数
    # (sub 全量拉取架构下 sub 级信号 — sub_feedback 主键 sub 无 product 维度
    # = 跨产品全局聚合 — 单产品退订不误杀共享 sub — 见 rereview-deploy 待续)
    per_sub_matched: dict[str, int] = {}  # sub → 本轮该 sub 帖被匹配数
    per_sub_pooled: dict[str, int] = {}   # sub → 本轮该 sub 帖入池数
    # 2026-08-22 用户定调: 候选来源透明 — kw_type (tail/competitor/comment)
    # 2026-08-23 Review 修复: 防御 — 列缺失时空 map (管线不挂, 迁移由 mcp_server init 兜底)
    kw_type_map = {}
    try:
        kw_type_map = dict(c.execute(
            "SELECT kw, kw_type FROM product_keywords WHERE product_id=?", (pid,)).fetchall())
    except Exception:
        kw_type_map = {}
    try:
        for i, p in enumerate(posts):
            s = scores.get(i) or {}
            sc = int(s.get("score") or 0)
            # A1: sub 帖被匹配计数 (matched — 该 sub 帖进本轮评估)
            _psub = (p.get("sub") or "").lstrip("r/")
            if _psub:
                per_sub_matched[_psub] = per_sub_matched.get(_psub, 0) + 1
            # E6: 每词命中计数 (matched)
            _kw = p.get("kw") or ""
            if _kw:
                st = per_kw.setdefault(_kw, [0, 0])
                st[0] += 1
            # v5.0 (2026-08-20 用户定稿): 已评分排除 — 所有候选记 scored_posts
            # (含 <20 弱帖, 防止每轮重复打分; 语义: 同一订阅已评过永不重评)
            if p.get("url"):
                c.execute(
                    "INSERT OR IGNORE INTO scored_posts (sub_id, url, score, scored_at) "
                    "VALUES (?,?,?,?)",
                    (sub_id, p.get("url"), sc, now))
            if sc < SCORE_THRESHOLD:
                continue
            intent = "strong" if sc >= 60 else "medium" if sc >= 30 else "weak"
            _kwt = kw_type_map.get(_kw, "tail") or "tail"
            # 两步召回 (2026-09-03): reason 附需求信号 (可追溯, 不覆盖 LLM reason)
            _reason = str(s.get("reason", "") or "")[:260]
            if p.get("signal"):
                _reason = f"{_reason} [信号: {p['signal']}]"
            cur = c.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, title, body, subreddit, score, reason, intent, status, created_at, kw, kw_type) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, info["api_key"], p.get("url") or "", p.get("title") or "",
                 (p.get("body") or "")[:40000], p.get("sub") or "", sc, _reason, intent,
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
    # M5: (sub,kw) 关联 — 事务外记录 (防 database is locked, 独立连接)
    from vibedollar_v2.pipeline.sub_system import record_top_kws
    for sub, kw in top_kws_pairs:
        record_top_kws(sub, kw)
    # A1 (2026-09-02 rereview): sub 反馈生产写入 — 该 sub 帖被匹配/入池数喂
    # record_sub (sub_feedback.query_count/hit_count/avg_score 恢复累计 —
    # 供 decide_sub → sub_pull 保留/淘汰 — sub 全量拉取架构下必需)
    try:
        from vibedollar_v2.pipeline.feedback import record_sub
        for _s, _m in per_sub_matched.items():
            record_sub(_s, hit=per_sub_pooled.get(_s, 0), pool_empty=False)
    except Exception:  # noqa: BLE001 — sub 反馈失败不影响主流程
        pass
    # 2026-08-21 Review E6 修复: 词表现回填 kw_feedback (V3 主链路原无写入方)
    # 完整 record 语义: query_count+1 / hit=该词匹配帖数 / n_pooled=该词入池数
    # 复评修正: 无匹配词也 record (hit=0) — 保 query_count 完整 (词被使用过)
    try:
        from vibedollar_v2.pipeline.feedback import record_kw
        all_kws = dict.fromkeys(list(per_kw.keys()) + [k for k in kws])
        for kw in all_kws:
            matched, n_pooled = per_kw.get(kw, (0, 0))
            # A'' (2026-08-29): 传 product_id=pid (产品实体 id — _product_id 桥接;
            # sub_id 是订阅 id 序列 — 误传会写错 product_keywords 行)
            record_kw(kw, "", matched, False, n_pooled, pid or 0)
    except Exception:  # noqa: BLE001 — 回填失败不影响主流程
        pass

    # 2026-08-21 评论级线索: 专属词表 → comment_store FTS 匹配 → 入池
    # (评论短 + 词直接命中 = 强信号, 基础分 50; 用户评分定最终去留)
    comments_pooled = _match_comments(pid, kws, info, sub_id, kws)
    if comments_pooled:
        pooled += comments_pooled

    return {"ok": True, "sub_id": sub_id, "kws": len(kws), "matched": len(posts),
            "scored": len(scores), "pooled": pooled,
            "comments_pooled": comments_pooled,
            "t": round(time.time() - t0, 1)}


# ── 方案 C: 冷启动预打分 → 评分历史 ≥3 → 交还用户 (2026-08-22) ──
GRACE_SCORE_THRESHOLD = 3  # 交还判定: 对齐 word_optimizer.MIN_SAMPLE_FOR_TRUST


def _has_user_scoring(sub_id: int) -> bool:
    """该订阅是否有 ≥N 条用户评分历史 (交还判定: 用户已证明会自己打分)。

    P0-1 v2 (2026-08-28 review 修正): 窗口密度校验 — 任意 60s 窗口
    内 ≥3 条评分 = 批量脚本特征 → 不交还。
    v1 缺陷修复: ① 首尾跨度可被分批绕过 (3 批间隔>60s) → 改滑窗密度;
    ② 空串/解析失败 → 保守返回 False (不交还, 不放行漏洞);
    ③ 真实用户 60s 内集中评 3 条 → 不交还 (方向保守, 轻微误伤可接受)。
    """
    c = _conn()
    try:
        rows = c.execute(
            "SELECT scored_at FROM scoring_feedback "
            "WHERE sub_id=? AND user_verdict != '' ORDER BY scored_at",
            (sub_id,)).fetchall()
        if len(rows) < GRACE_SCORE_THRESHOLD:
            return False
        try:
            import time as _tm
            t = []
            for r in rows:
                s = str(r[0])[:19]
                if len(s) == 19:
                    try:
                        t.append(_tm.mktime(_tm.strptime(s, "%Y-%m-%d %H:%M:%S")))
                    except Exception:  # noqa: BLE001
                        pass
            if len(t) < GRACE_SCORE_THRESHOLD:
                return False  # 空串/解析失败条目过多 → 保守不交还
            # 总跨度 <60s (整体批量) → 脚本
            if t[-1] - t[0] < 60:
                return False
            # 滑窗密度: 任意 [t[i], t[i]+60) 内 ≥3 条 → 批量脚本
            n = len(t)
            for i in range(n):
                j = i
                while j < n and t[j] - t[i] < 60:
                    j += 1
                if j - i >= GRACE_SCORE_THRESHOLD:
                    return False
            return True
        except Exception:  # noqa: BLE001
            return False  # 解析异常 → 保守不交还
    finally:
        c.close()


def _pool_raw(posts: list[dict], pid: int, kws: list[str], sub_id: int,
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
            cur = c.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, title, body, subreddit, score, reason, intent, status, created_at, kw, kw_type) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, info["api_key"], p.get("url") or "", p.get("title") or "",
                 (p.get("body") or "")[:40000], p.get("sub") or "", sc, _reason, "unknown",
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
        for kw in dict.fromkeys(list(per_kw.keys()) + [k for k in kws]):
            matched, n_pooled = per_kw.get(kw, (0, 0))
            # A'' (2026-08-29): 传 product_id=pid — 写 product_keywords 表现列
            record_kw(kw, "", matched, False, n_pooled, pid)
    except Exception:  # noqa: BLE001
        pass
    comments_pooled = _match_comments(pid, kws, info, sub_id, kws)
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
    """
    from vibedollar_v2.pipeline import post_store
    n_pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    seen_urls = set()
    try:
        c = post_store._conn()
        try:
            for kw in kws:
                hits = post_store.fts_match_comments(kw, limit=COMMENT_MATCH_LIMIT,
                                                     only_new=True)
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
