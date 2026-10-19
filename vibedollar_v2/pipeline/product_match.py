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


# ── 2026-09-18 (P1 冷启动静默空转 + 文案误导) ─────────────────────────────
# 两道闸门 (sub 清单空 / 词表空) 原先**静默跳过**本轮: 阻塞原因只写在返回值
# 的 note 里, 从不落 run_log —— 该行与"跑了但语料没料"完全同形
# (kws=0 matched=0 scored=0 pooled=0), 运维无从区分真因。
# 后果 (e2e-product-flow-report-20260918 §4/P1): 新客户按文档只调
# vibe_subscribe 后, 三个面向用户的入口 (vibe_subscribe 文案 / vibe_leads
# source_status=waiting / vibe_sub_health gap_reason=stock_low) 全在说
# "正在搜索", 而按代码是**永远不会**产出候选 → 客户等一个永不到来的结果。
#
# 现: ① 判定收敛到 setup_state() —— 三个入口与管线读**同一份**判定, 防文案漂移;
#     ② 闸门命中落一条 pipeline_blocked 告警行 (带频控, 见 _log_config_block);
#     ③ 闸门返回值带 blocked/block_reason, 让轮次日志能区分两类空转。
# 纪律: 只提示不代生成 —— 服务端零 LLM 承诺不变, 词表/sub 清单仍由消费方 agent 写。
CONFIG_MISSING_KEYWORDS = "no_keywords"    # 词表空 (product_keywords 无 active/monitor 词)
CONFIG_MISSING_SUB_LIST = "no_sub_list"    # sub 清单空 (product_sub_list 无行)

# 缺配置 → 客户 agent 的"下一步" (工具名 + 一句话; 顺序 = 建议动作顺序)
#
# 2026-09-19 (G1②): 关键词那一步改推 **vibe_keyword_add_batch** —— 原先推的是
# 逐词工具 vibe_keyword_add, 而一个冷启动订阅的初词表是 8~14 个词 → agent 只能
# 逐条调, **必然**撞上 free 档的 write 桶 (5 req/60s; 实测第 6 次即被拒)。
# batch 工具**本来就在** (mcp_server.py 顶部工具面已列, 与逐词同源、同留痕、
# 同 canonical 归一), 一次调用完成一整批 → 新建订阅的写调用从 6+ 次降到 1 次
# (subscribe + batch + sub_list_update = 3 次 < 5/60s), 限流冲突消失。
TOOL_STEPS: dict[str, str] = {
    CONFIG_MISSING_KEYWORDS: ("vibe_keyword_add_batch (一次调用补齐关键词词表"
                              " — 批量, 不逐个占限流窗)"),
    CONFIG_MISSING_SUB_LIST: "vibe_sub_list_update (定 sub 搜索面清单)",
}
MISSING_LABELS: dict[str, str] = {
    CONFIG_MISSING_KEYWORDS: "关键词词表为空",
    CONFIG_MISSING_SUB_LIST: "sub 清单为空",
}

# ── 2026-09-19 (G7): 三套状态词表的**单一映射表** ──────────────────────────────
# 问题: 同一个"没货"在三个地方用三套词说 —— setup{config_missing, missing[]} /
#   vibe_leads.source_status / vibe_sub_health 的 gap_reason(+pool_gap_*),
#   外加 commitment_assessment.gap_reason。名字相近但**回答的问题不同**,
#   客户与 agent 容易互相翻译错 (实测: 把 pool_gap_reason=stock_low 读成"订阅坏了")。
# 做法 (owner 给的二选一里选了"给一份映射表"): 不强行收敛 —— 三套确实各自回答
#   不同问题 (理由与 vibe_sub_health.scope_notes 同款) —— 而是把**唯一一份**映射
#   放在这里, 由 vibe_subscribe / vibe_leads / vibe_sub_health 原样带出
#   (state_legend), 文档 docs/core/03-product-billing.md 引用同一份口径。
# 纪律: 改任何一套词表都必须同时改这里 + 文档, tests/test_state_legend.py 会红。
STATE_LEGEND: dict = {
    "schema": "vibedollar.state_legend/1",
    "note": ("三套词表回答三个不同问题, 不要互相翻译: setup = 你还没配好(永久); "
             "source_status = 这次调用为什么不给你货(本次); "
             "gap_reason = 库存/供给为什么不够(滚动)。"),
    "vocabularies": {
        "setup": {
            "where": "vibe_subscribe.setup / vibe_leads.data.setup / vibe_sub_health.setup",
            "question": "订阅的配置面是否齐全 (词表 + sub 清单)",
            "values": {
                "config_missing=false": "配置齐全 —— 只受采集/匹配周期约束",
                "config_missing=true": ("缺词表或 sub 清单, **在补齐之前永远不会产出"
                                        "候选** (这不是「正在搜索」)"),
                "missing=[no_keywords]": "关键词词表为空",
                "missing=[no_sub_list]": "sub 搜索面清单为空",
                "next_steps[]": ("该补哪一步 (工具名); 关键词走 vibe_keyword_add_batch "
                                 "一次调用补齐整批"),
            },
        },
        "source_status": {
            "where": "vibe_leads.data.source_status",
            "question": "**这一次**调用为什么不给你候选 (或给了)",
            "values": {
                "ok": "有货, 本次已交付",
                "pending": "peek=true 只读清单 (未计费, 不是本次领取结果)",
                "locked": "已有 >=PENDING_LOCK 条已领取未判定 —— 先 vibe_submit_score",
                "waiting": "配置齐全, 但这一轮池里还没料 (等采集/匹配周期)",
                "exhausted": "配置齐全, 池已领空",
                "config_missing": "缺词表/sub 清单 -> 永远不会出候选 (见 setup)",
            },
        },
        "gap_reason": {
            "where": "vibe_sub_health.pool_gap_reason (兼容别名 gap_reason)",
            "question": "候选池够不够支撑**今天**的交付 (库存/日线口径)",
            "values": {
                "config_empty": "缺配置 (同 setup.config_missing, 优先级最高)",
                "stock_low": "可交付库存 < 20",
                "under_line": "今日入池 < 日线",
                "ok": "够",
            },
        },
        "commitment_gap_reason": {
            "where": ("vibe_sub_health.commitment_assessment.gap_reason "
                      "(兼容别名 assessment.*)"),
            "question": ("按当前供给速率, **本月承诺**还能不能交满 —— "
                         "与 gap_reason 可以合法地不一致"),
            "values": {
                "collecting": "采集停机/不足 —— 扩词无用",
                "no_data": "尚无评分样本, 无法判断质量",
                "supply_ceiling": "填不满额度且供给速度不够 (面/垂直热度限制)",
                "capacity": "需求速度 > 每日硬上限 (节流是瓶颈)",
                "word_face": "相关率过低 (扩词/换词)",
                "ok": "无风险",
            },
        },
    },
}
# 缺配置告警的频控 (秒): 生产实测 23 个 active 订阅无 sub 清单, 管线 30min
# 一轮 → 无频控时每天 1100+ 行同一句话 (告警疲劳, 反而没人看)。同一
# (sub, gate) 6 小时内只记一条; 状态没变本来就不是新信息。
CONFIG_ALERT_COOLDOWN_SEC = 6 * 3600


def setup_state(sub_id: int, conn=None) -> dict:
    """冷启动配置完备度 (纯查询, 零 LLM) —— 三个入口与管线的**单一判定源**。

    词表 (product_keywords, status in active/monitor) 与 sub 清单
    (product_sub_list) **任一为空** → 管线每轮都在闸门处直接返回 → 该订阅
    **永远不会**产出候选。这与"在跑、但这一轮语料里没料"是两回事, 必须能被
    调用方与巡检区分 (e2e 2026-09-18 §4/P1)。

    conn: 复用调用方连接 (mcp_server 各工具已有 conn — 免得为一个只读判定再开
          一条连接)。不传则自己开。

    返回:
      kw_count        参与匹配的词数 (post+comment 全类型, 与取词源同谓词)
      sub_list_count  该订阅 sub 清单条数
      product_id     products 关联 id (0 = 词表无处可挂 —— 也算缺词表)
      config_missing True = 缺配置 (**永远不会跑**), 不是"没料"
      missing        ["no_keywords"] / ["no_sub_list"] / 两者
      missing_labels 人类可读的"缺什么" (供文案直接拼)
      next_steps     该补哪一步 (工具名 + 一句话; 只提示, 不代生成)
    """
    out: dict = {"kw_count": 0, "sub_list_count": 0, "product_id": 0,
                 "config_missing": False, "missing": [], "missing_labels": [],
                 "next_steps": [],
                 # 2026-09-2x (owner: 理顺 agent<->app 协作): **供需四段缺失**单独成一项 ——
                 #   它**不阻塞产出** (所以绝不进 missing / 不置 config_missing), 但它是
                 #   **判定口径**: product_match/batch_score 把 sd_json 当"供需恒值"喂进评分
                 #   上下文, 空着 = 评分缺产品定位。2026-09-05 后端去 LLM 后 sd_json
                 #   **不再自动生成** -> 只能靠 vibe_sd_update (app 手填 / agent 生成后回传),
                 #   所以两端都必须被提示 (app 侧见供需 tab 的空态说明)。
                 "sd_missing": False, "recommended_steps": []}
    own = conn is None
    try:
        c = conn if conn is not None else _conn()
    except Exception:  # noqa: BLE001 — 连不上库 → 按"无法判定"降级 (不误报缺配置)
        return out
    try:
        pr = c.execute("SELECT product_id, sd_json FROM product_subs WHERE id=?",
                       (sub_id,)).fetchone()
        pid = int((pr[0] if pr else 0) or 0)
        out["product_id"] = pid
        out["sd_missing"] = not str((pr[1] if pr else "") or "").strip()
        if pid:
            out["kw_count"] = int(c.execute(
                "SELECT COUNT(*) FROM product_keywords WHERE product_id=? "
                "AND status IN ('active','monitor')", (pid,)).fetchone()[0] or 0)
        out["sub_list_count"] = int(c.execute(
            "SELECT COUNT(*) FROM product_sub_list WHERE sub_id=?",
            (sub_id,)).fetchone()[0] or 0)
    except Exception:  # noqa: BLE001 — 判定失败 → 降级为"未缺配置", 不误导
        return out
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    if out["kw_count"] <= 0:
        out["missing"].append(CONFIG_MISSING_KEYWORDS)
    if out["sub_list_count"] <= 0:
        out["missing"].append(CONFIG_MISSING_SUB_LIST)
    out["missing_labels"] = [MISSING_LABELS[m] for m in out["missing"]]
    out["next_steps"] = [TOOL_STEPS[m] for m in out["missing"]]
    out["config_missing"] = bool(out["missing"])
    # 建议 (**非阻塞**): 供需四段为空 -> 提示调用方 (agent/app) 去补判定口径
    if out["sd_missing"]:
        out["recommended_steps"] = [SD_STEP]
    return out


# 2026-09-2x: 供需四段 (判定口径) 缺失时的**单一文案源** —— app 供需 tab 与 agent 侧的
#   recommended_steps 都引用它, 免得两处各写一句 ("三个入口各说各话"的老问题)。
SD_STEP = ("vibe_sd_update — 供需四段为空 (判定口径/评分上下文): "
           "由你的 LLM 按产品生成 supply_side/demand_side/core_friction/demand_pain "
           "四段后回传; 不填也能出候选, 但评分会缺产品定位 (后台**不会**自行生成)")


# ── 语言 (owner 2026-09-2x: "agent 端应该配置默认语言, 以防语言漂移") ──────────
#   背景: 同一个账号里 sub 400 的供需四段是**中文** (我自己写的)、sub 375 是**英文**
#   (回填生成器只会英文) → 两侧上下文语言不一致 = 漂移。根因不是"谁写错了", 而是
#   **没有权威的目标语言**: agent 只能凭感觉选。
#   口径 (三级回落, 订阅级优先): product_subs.lang → api_keys.lang → **自动判**
#   (按 product_en/product 的中文占比)。服务端在 vibe_leads/vibe_sd_update 的响应里
#   回带 lang + lang_source, agent 照着写就不会再漂。'' = 未配置 (= 自动)。
LANG_CHOICES = ("", "en", "zh")
LANG_LABELS = {"en": "English", "zh": "中文"}
_CJK_RE = None


def detect_lang(*texts) -> str:
    """按中文字符占比判语言 (纯函数): 中文占非空白字符 > 8% → zh, 否则 en。

    阈值取 25% 而不是"有没有中文": 短标题里混几个汉字很常见
    ("AI dog walker app 抖音风格" = 4/18 ≈ 22% → 判 en), 而**真用中文写**的产品描述/
    四段占比通常 >60% ("独立遛狗排班 + 客户记账工具" ≈ 93% → zh)。
    """
    total = cjk = 0
    for t in texts:
        for ch in str(t or ""):
            if ch.isspace():
                continue
            total += 1
            if "\u4e00" <= ch <= "\u9fff":
                cjk += 1
    if total <= 0:
        return "en"          # 无文本 → 默认英文 (与生成器一致)
    return "zh" if (cjk / float(total)) > 0.25 else "en"


def resolve_lang(conn, sub_id: int) -> dict:
    """该订阅的**有效语言** + 来源 (订阅级 → 账号级 → 自动判)。纯查询, 失败降级 auto。"""
    out = {"lang": "en", "lang_source": "auto", "lang_note": ""}
    try:
        row = conn.execute(
            "SELECT s.lang, a.lang, s.product_en, s.product FROM product_subs s "
            "LEFT JOIN api_keys a ON a.api_key = s.api_key WHERE s.id=?", (sub_id,)).fetchone()
    except Exception:  # noqa: BLE001 — 判语言失败不该影响主流程
        return out
    if not row:
        return out
    sub_lang, acc_lang, en, prod = (str(row[0] or ""), str(row[1] or ""),
                                    row[2] or "", row[3] or "")
    if sub_lang in ("en", "zh"):
        out.update(lang=sub_lang, lang_source="sub")
    elif acc_lang in ("en", "zh"):
        out.update(lang=acc_lang, lang_source="account")
    else:
        out.update(lang=detect_lang(en, prod), lang_source="auto")
    out["lang_note"] = ("目标语言 %s (来源: %s) —— 供需四段/判定草稿都用它, 别混"
                        " (vibe_set_lang 可改账号默认)"
                        % (LANG_LABELS.get(out["lang"], out["lang"]), out["lang_source"]))
    return out


def sd_missing_message() -> str:
    """供需四段缺失的提示 (供 vibe_leads / vibe_subscribe / app 共用)。"""
    return ("本订阅**尚无供需四段** (判定口径) — 它决定 agent 与你本人判定相关性时依据的"
            "产品定位。后台不代生成: 请调 vibe_sd_update 由你的 LLM 生成后回传"
            " (或在 app 的供需 tab 手填四段)。")


def config_missing_message(st: dict, prefix: str = "") -> str:
    """缺配置的统一引导文案 (只提示, 不代生成)。

    三处**共用同一份** (vibe_subscribe 的 message / vibe_leads 0 候选的 message /
    vibe_sub_health 的 gap_detail) —— 单源才有"三个入口不再各说各话"的保证,
    守护测试直接断言这三处文本同源。
    """
    if not st or not st.get("config_missing"):
        return ""
    what = "、".join(st.get("missing_labels") or [])
    steps = "; ".join(st.get("next_steps") or [])
    # ⚠️ 本函数**不得**包含"正在搜索"字样 (哪怕是否定句) —— 它是空配置路径的
    # 唯一文案源, 客户端/agent 可能在文本里做关键词判定; 守护测试也据此逆测
    # (tests/test_cold_start_config.py A4/D2)。语义由 source_status/gap_reason
    # 的**字段值**承担, 文案只负责说清"缺什么 + 调哪个工具"。
    return (f"{prefix}配置不全 ({what}) — 在补齐之前本订阅**永远不会产生任何候选**"
            "(后台不会自行补, 补之前等多久都一样): 下一步必须调 " + steps +
            "。这两步缺任一步 = 永不出候选。")


def _log_config_block(sub_id: int, st: dict) -> None:
    """闸门命中 → 落一条可见 blocker 告警 (不再静默 skip)。

    ok=False: 这是**需要消费方动作**的状态 (补词表/sub 清单), 巡检的
    recent_errors 与 ops 看板都能看见, 与"跑了但没料"的 pipeline_sub 区分。
    带频控 (CONFIG_ALERT_COOLDOWN_SEC) —— 同状态重复记只会淹没日志。
    """
    gate = ",".join(st.get("missing") or [])
    if not gate:
        return
    try:
        from vibedollar_v2.pipeline import run_log
        if CONFIG_ALERT_COOLDOWN_SEC > 0:
            hours = max(1, int(CONFIG_ALERT_COOLDOWN_SEC // 3600))
            prev = run_log.latest(hours=hours, event="pipeline_blocked",
                                  product=f"sub{sub_id}", limit=1)
            # ⚠️ 必须**整词相等**比较: detail 首个空格分隔 token = "gate=<set>"。
            # 用 startswith 会把 "gate=no_keywords" 误判为等于
            # "gate=no_keywords,no_sub_list" (前者是后者的前缀) → 补了 sub 清单
            # 后 gate 变化却不记新告警, 运维看不到状态推进 (守护测试 E2/E3 抓住过)。
            _prev_gate = (str(prev[0].get("detail") or "").split(" ")[0] if prev else "")
            if _prev_gate == "gate=" + gate:
                return          # 同 (sub, gate) 近期已告警 → 不重复记
        run_log.log(
            "pipeline_blocked", False, product=f"sub{sub_id}",
            detail=(f"gate={gate} kw_count={st.get('kw_count', 0)} "
                    f"sub_list_count={st.get('sub_list_count', 0)} "
                    "action=vibe_keyword_add,vibe_sub_list_update"),
            err="配置不全 — 本轮未匹配 (补词表 + sub 清单后自动开始)")
    except Exception:  # noqa: BLE001 — 告警失败不影响管线返回
        pass


def _blocked_result(sub_id: int, gate: str, note: str, t0: float,
                    st: dict | None = None) -> dict:
    """闸门命中的统一返回 (带机器可读的阻塞原因 + 落告警)。"""
    st = st or setup_state(sub_id)
    _log_config_block(sub_id, st)
    return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0, "pooled": 0,
            "kws": st.get("kw_count", 0),
            "blocked": True, "block_reason": gate,
            "setup": st,
            "note": note,
            "t": round(time.time() - t0, 1)}


# ══ 2026-10-15 (owner 定调): 词表体检 —— 零命中词上报 + 好词范例 ═════════════
# 背景 (实测 2026-10-15, product_subs.id=461):
#   24 个词在清单内 **4,125 篇**语料里只命中 21 条, 其中 **21 个词零命中 (87.5%)**。
#   根因**不是速度**(匹配 24 词仅 0.44s)、**也不是语料**(库里 4,125 篇),
#   而是**词写成了"产品功能描述长句"** —— 匹配走 postgres
#   `websearch_to_tsquery('english', kw)` = **隐式 AND**: 词里每个实词都必须出现。
# 同语料对照实测 (product 461 的 sub 清单, 4,125 篇):
#   "any app that adds words you tap to a review queue" (11 词) → 0
#   "app that adds words to a review queue"             (8 词) → 0
#   "app that adds words to a queue"                    (7 词) → 0
#   "add words to review queue"                         (5 词) → 0
#   "add words to anki"                                 (4 词) → 5   ← 大众工具名+自然动作
#   "how to learn vocabulary"                           (4 词) → 90  ← 用户口语问句
#   "vocabulary while reading"                          (3 词) → 32
#   "how do you learn new words"                        (6 词) → 30
#   → 同一语料换成"用户口语句式", 产出 15 → ~150 篇 (×10)。
# ⇒ 所以: **零命中词必须主动上报给 agent**, 并附**好词范例**。owner 原话:
#   「零命中的词要报告给 agent, 让 agent 修改关键词, 最好给 agent 反馈最佳的
#     关键词范例, 例如 vibedollar 自订阅的关键词多轮优化后效果就很好」。
#   → 范例直接取 product 139 (vibedollar 自订阅, 19 个 monitor 沉淀词, 实测入池 4,813)。
KW_HEALTH_MIN_CORPUS = 200   # 清单内语料 < 此值 → 判"语料不足", 不指责词面
KW_HEALTH_ZERO_BAD = 0.60    # 零命中词占比 ≥ 60% → keywords_too_narrow
KW_HEALTH_ZERO_WEAK = 0.30   # ≥ 30% → keywords_weak
KW_HEALTH_MAX_WORDS = 60     # 体检最多测这么多词 (实时 FTS 实测 ~32ms/词)
KW_HEALTH_TOP_N = 5
# 语料计数封顶 —— **性能关键**: post_store 实测 179 万行, 裸 count(*) + lower(sub) IN(...)
#   走 idx_post_sub_utc 全索引扫 → **12.25s** (会拖垮工具调用); 外层套 LIMIT 后实测
#   **18ms**(有语料) / **0.16ms**(零语料) —— 快 680 倍。我们只需要知道"够不够", 不需要精确值。
#   超上限时 corpus_posts 记 封顶值+1 且 corpus_capped=True (文案用 "≥")。
KW_HEALTH_CORPUS_CAP = 2000

KW_PLAYBOOK: dict = {
    "why": ("匹配是 websearch_to_tsquery 的**隐式 AND** —— 词里每个实词都必须在"
            "同一篇帖子里出现。⇒ **词越长、越像产品说明书, 命中越接近 0。**"),
    "rules": [
        "写**目标用户自己会说的话**(口语 / 提问式), 不要写产品功能描述。",
        "砍掉无实义的连接词 (app / that / to a / queue / with built in), 只留实词。",
        "竞品词用**大众工具名 + 自然动作**('add words to anki' ✅); "
        "不要'小众名 + alternative'('lingq alternative' ❌ 实测 0 命中)。",
        "**领域黑话可以用**('sentence mining' / 'comprehensible input') —— "
        "那是用户自己的说法, 实测有命中。",
        "长度不是唯一因素: 'how do you learn new words'(6 词)=30 命中, "
        "'app that adds words to a queue'(7 词)=0 —— 关键在**有没有实义 + 是否用户口吻**。",
    ],
    "templates": [
        "how to <做某事>", "how do you <做某事>", "best way to <做某事>",
        "<某事> while <另一件事>", "where to find <某类人/物>",
        "<大众工具名> alternative", "<动作> <具体对象>",
    ],
    # ── 好词范例: 两个**实测零零命中**的已上线产品 (2026-10-15 体检) ──
    #   风格 A = 口语问句 (product 139, vibedollar 自订阅; 19 词零命中 0/19,
    #            清单内 166,116 篇语料命中 3,350 篇, 累计入池 4,813 条)
    "good_examples": [
        "how to get first customers",
        "find customers on reddit",
        "where to find b2b clients",
        "where do my customers hang out",
        "how to find b2b leads on reddit",
        "b2b saas lead generation",
        "reddit prospecting tool",
        "best way to get first customers",
        "how to find customers on reddit",
        "reddit lead generation tool",
    ],
    #   风格 B = 短名词短语 (2-3 词): product 397 PulseBoard / 400 WalkLoop, 均 0 零命中
    "good_examples_short": [
        "feedback tool",            # PulseBoard: 2,908 命中
        "feature requests",         # PulseBoard:   433
        "product roadmap",          # PulseBoard:   269
        "pet sitter schedule",      # WalkLoop:      64
        "dog walking app",          # WalkLoop:      58
        "pet sitting app",          # WalkLoop:      36
    ],
    "proven_styles": [
        "风格 A · 口语问句 (4-6 词, 命中量最大): how to … / where to find … / "
        "best way to … / how do you …",
        "风格 B · 短名词短语 (2-3 词, 最稳): <品类> tool / <品类> app / "
        "<核心名词> <核心名词>",
        "两者都实测 0 零命中; 共同点是**全是实词、全是用户自己的说法**。",
    ],
    # ── 反例: product 461 原词里实测零命中的 (写成了产品功能描述) ──
    "bad_examples": [
        "any app that adds words you tap to a review queue",
        "ebk reader with built in dictionary and review",
        "tool to collect new words from articles",
        "subtitle word lookup for language learning",
        "lingq alternative",
        "save looked up words automatically",
    ],
}


def keyword_health(conn, sub_id: int, cap: int = KW_HEALTH_MAX_WORDS) -> dict:
    """词表体检 (纯读, 零 LLM): **实时** FTS 统计每个在用语词的命中数。

    为什么不能用 `product_keywords.hit_count`: 它是**累积列**, 新词要先跑几轮才有数,
    而 agent 恰恰在"刚写完词"那一刻最需要反馈 —— 所以这里当场用当前语料实测。

    返回: {total, measured, corpus_posts, sub_list_count,
           zero_hit: [kw...], zero_hit_n, zero_hit_pct,
           weak: [{kw,hit}], top: [{kw,hit}], verdict, advice, playbook}
    verdict ∈ no_keywords / no_corpus / keywords_too_narrow / keywords_weak / ok
    """
    out: dict = {"total": 0, "measured": 0, "corpus_posts": 0, "corpus_capped": False,
                 "sub_list_count": 0, "zero_hit": [], "zero_hit_n": 0,
                 "zero_hit_pct": 0.0, "weak": [], "top": [],
                 "verdict": "ok", "advice": ""}
    try:
        from vibedollar_v2.pipeline import post_store as _ps
    except Exception as e:  # noqa: BLE001 — 拿不到匹配层就没法体检
        out["err"] = str(e)[:120]
        return out
    try:
        pid_row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=?", (sub_id,)).fetchone()
        pid = int((pid_row or [0])[0] or 0)
        subs = [r[0] for r in conn.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id=?", (sub_id,)).fetchall()]
        out["sub_list_count"] = len(subs)
        kws = [r[0] for r in conn.execute(
            "SELECT kw FROM product_keywords WHERE product_id=? "
            "AND status IN ('active','monitor') ORDER BY hit_count DESC, kw",
            (pid,)).fetchall()] if pid else []
        out["total"] = len(kws)
        if not kws:
            out["verdict"] = "no_keywords"
            out["advice"] = ("词表为空 — 用 vibe_keyword_add_batch 补词后才会产出候选。"
                             "写词前先看 playbook 的 rules / good_examples。")
            return out
        if not subs:
            out["verdict"] = "no_corpus"
            out["advice"] = ("sub 清单为空 — 先 vibe_sub_list_update 定搜索面; "
                             "只有清单内 sub 的语料才会被匹配。")
            return out
        try:
            ph = ",".join("?" * len(subs))
            # 外层 LIMIT = 计数封顶 (见 KW_HEALTH_CORPUS_CAP 说明: 裸 count 12.25s → 18ms)
            out["corpus_posts"] = int(conn.execute(
                "SELECT count(*) FROM (SELECT 1 FROM post_store "
                "WHERE lower(sub) IN (" + ph + ") LIMIT %d) t"
                % (KW_HEALTH_CORPUS_CAP + 1),
                tuple(s.lower() for s in subs)).fetchone()[0] or 0)
            out["corpus_capped"] = out["corpus_posts"] > KW_HEALTH_CORPUS_CAP
        except Exception as e:  # noqa: BLE001 — 语料计数失败不阻断体检
            out["corpus_posts"] = 0
            out["corpus_err"] = str(e)[:80]
        _cp = ("≥%d" % KW_HEALTH_CORPUS_CAP) if out["corpus_capped"] else str(out["corpus_posts"])
        out["corpus_label"] = _cp
        # 实时 FTS 逐词命中 (封顶 cap 个词, 防超大词表把工具调用拖慢)
        hits: list = []
        for kw in kws[:max(1, int(cap))]:
            try:
                hits.append((kw, len(_ps.fts_match(kw, subs=subs))))
            except Exception:  # noqa: BLE001 — 单词失败不影响其余
                hits.append((kw, -1))
        hits = [h for h in hits if h[1] >= 0]
        out["measured"] = len(hits)
        if not hits:
            return out
        zero = [k for k, n in hits if n == 0]
        out["zero_hit"] = zero[:40]
        out["zero_hit_n"] = len(zero)
        out["zero_hit_pct"] = round(100.0 * len(zero) / len(hits), 1)
        out["weak"] = [{"kw": k, "hit": n} for k, n in hits if n == 1][:10]
        out["top"] = [{"kw": k, "hit": n}
                      for k, n in sorted(hits, key=lambda x: -x[1])
                      if n > 0][:KW_HEALTH_TOP_N]
        # ── 判级 + 给 agent 的下一步 ──
        if out["corpus_posts"] < KW_HEALTH_MIN_CORPUS:
            out["verdict"] = "no_corpus"
            out["advice"] = (
                "清单内只有 %s 篇语料 — 太少, 不是词面问题。先换/加**已在拉取池**的 "
                "sub (vibe_sub_catalog 看候选 + vibe_sub_list_update --mode add), "
                "或等后台批量取货。" % _cp)
        elif out["zero_hit_pct"] >= KW_HEALTH_ZERO_BAD * 100:
            out["verdict"] = "keywords_too_narrow"
            out["advice"] = (
                "库内有 %s 篇语料, 但 %d/%d 个词**一条都没命中** —— 词被写成了"
                "产品功能描述。按 playbook.rules 与 good_examples 改成**用户口语句式**"
                "(how to … / … while … / 大众工具名 + 自然动作), 用 "
                "vibe_keyword_add_batch 覆盖后 ≤60s 生效。"
                % (_cp, len(zero), len(hits)))
        elif out["zero_hit_pct"] >= KW_HEALTH_ZERO_WEAK * 100:
            out["verdict"] = "keywords_weak"
            out["advice"] = (
                "库内有 %s 篇, %d/%d 个词零命中 — 偏弱。建议把 zero_hit 里最长的几个"
                "改短并改成口语问句 (见 playbook.good_examples)。"
                % (_cp, len(zero), len(hits)))
        else:
            out["verdict"] = "ok"
            out["advice"] = "词面命中正常 (库内 %s 篇, 零命中 %d/%d)。" % (
                _cp, len(zero), len(hits))
    except Exception as e:  # noqa: BLE001 — 体检是辅助信息, 绝不拖垮主流程
        out["err"] = str(e)[:120]
    return out




# ── 循环活性告警 (2026-09-22) ─────────────────────────────────────────────
# 由来 (实测): 8 个非营销客户订阅里 **6 个的判定停在 11~14 天前或从未判过**,
# 而库存堆着 (345: 5,003 待领 / 90% >7d; 397+398: 1,162 条一次没判)。
# 服务端此前只在 gap_reason 里回答"供给够不够", **不回答"循环停没停"** ——
# 于是"卖出去但没人用"这件事在数据里是隐形的。本函数把"停了多少天"写成日志事件,
# 进同一本账 (vibe_supply_status.log[]) —— 客户看得懂, 我们排查时一眼定位。
JUDGE_STALE_DAYS = 3      # 超过 N 天没有判定 = 循环停了 (客户口径: 稳态每天一次就该判)


def _log_judge_stale(sub_id: int) -> None:
    """库存有货但很久没人判定 → 落一条 stale_judge (每天最多一条)。失败静默。"""
    try:
        from vibedollar_v2.pipeline import run_log
        c = _conn()
        try:
            last = c.execute(
                "SELECT MAX(scored_at) FROM scoring_feedback WHERE sub_id=?",
                (sub_id,)).fetchone()
            last_ts = (last[0] if last else "") or ""
            stock = pending = 0
            for st2, n2 in c.execute(
                    "SELECT status, COUNT(*) FROM lead_pool WHERE sub_id=? "
                    "AND status IN ('new','sent') GROUP BY status", (sub_id,)).fetchall():
                if st2 == "new":
                    stock = int(n2 or 0)
                elif st2 == "sent":
                    pending = int(n2 or 0)
        finally:
            c.close()
        if stock + pending <= 0:
            return                      # 没货 → 不是"停了", 是没料 (另一类问题)
        days = None
        if last_ts:
            try:
                _t = time.strptime(str(last_ts)[:19], "%Y-%m-%d %H:%M:%S")
                days = int((time.time() - time.mktime(_t)) // 86400)
            except Exception:  # noqa: BLE001 — 时间解析失败 → 当作"从未判过"
                days = None
        if days is not None and days < JUDGE_STALE_DAYS:
            return                      # 判定新鲜 → 不记 (不制造噪声)
        # 频控: 同一订阅每天最多一条 (否则每 30 分钟一轮会刷满账本)
        prev = run_log.latest(hours=24, event="stale_judge", product=f"sub{sub_id}", limit=1)
        if prev:
            return
        run_log.log(
            "stale_judge", True, product=f"sub{sub_id}",
            detail=("days=%s stock=%d pending=%d — 循环停摆: 有货没人判 "
                    "(host agent 该跑脚本/调度)" % (days if days is not None else "never",
                                                    stock, pending)),
            err="")
    except Exception:  # noqa: BLE001 — 告警失败绝不影响管线
        pass


def run_product_pipeline(sub_id: int, cfg=None) -> dict:
    """产品侧完整管线: 取词 → 匹配 → raw 入池 (score=0, 零 LLM)。返回统计。"""
    from vibedollar_v2.pipeline import word_pool
    t0 = time.time()
    info = _sub_info(sub_id)
    if not info or info["status"] != "active":
        return {"ok": False, "err": "sub not found/inactive", "sub_id": sub_id}

    # 2026-10-19: 养号功能整组下线（owner 定调，见 docs/mcp-tool-consolidation-plan-20261019.md §4.6）。
    #   原来这里分流到 warmup_match 跑养号帖匹配 → 产出进 lead_pool(track_type='warmup')。
    #   功能已下线：**不再取货**，返回 skipped（不再产生新行）。
    #   存量 92,017 行由 lead_order.claim_sql 的 track_type 过滤挡在领取之外，
    #   数据保留可回溯（删除会碰 RETURNING 列数契约，且只占 0.38% 空间）。
    try:
        from vibedollar_v2.pipeline import warmup_sub as _ws
        if _ws.is_warmup_sub_id(sub_id):
            return {"ok": True, "skipped": "warmup_retired", "sub_id": sub_id,
                    "note": "养号功能已下线（2026-10-19），不再取货"}
    except Exception:  # noqa: BLE001 — warmup_sub 后续会移除，import 失败也要继续走主线
        pass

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
        # 2026-09-18 (P1): 不再静默 return —— 落 pipeline_blocked 告警 +
        # 返回值带 blocked/block_reason/setup (调用方写进轮次日志, 可区分真因)。
        return _blocked_result(
            sub_id, CONFIG_MISSING_SUB_LIST,
            "sub 清单空 — v2.2 sub 锚点: 先用 vibe_sub_catalog 看候选, "
            "vibe_sub_list_update 定清单后自动开始匹配 (清单 sub 的帖+评语料)。"
            "**缺这一步 = 永远不会产出候选**", t0)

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
        # 2026-09-18 (P1): 同上 —— 静默 skip 改落告警 + 机器可读阻塞原因。
        return _blocked_result(
            sub_id, CONFIG_MISSING_KEYWORDS,
            "词表空 — 等消费方编排器补词 (vibe_keyword_add source=auto) 后自动开始匹配。"
            "**缺这一步 = 永远不会产出候选**", t0)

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
    _out = _pool_raw(posts, pid, kws, comment_kws, sub_id, info, t0, subs)
    # 2026-09-22: 循环活性告警 —— "有货但很久没人判" 必须可见 (实测 6/8 客户订阅中招)
    _log_judge_stale(sub_id)
    return _out


# ── 2026-09-05 (P3 后端去 LLM): 冷启动打分路径已移除 (batch_score 不再调用) ──
GRACE_SCORE_THRESHOLD = 3  # 保留常量 (文档/审计引用 — 判定语义已无调用方)


# ── (词 x sub) 排除格 (2026-09-21) ──────────────────────────────────────────
# 由调用方**声明**, 服务端只执行 —— 不是服务端自己算阈值然后偷偷停捞。
# 由来: 实测同一个词能在一个 sub 95%、在另一个 sub 0% (closed testing 95% / b2bmarketing 13%),
#   而搜索面是 (词 x 清单) 的笛卡尔积, 表达不了"这个词但不要在那个 sub"。
# 证据面见 todo.supply.stats.pairs (含 kw_rate_elsewhere / sub_rate_other_kw / hint);
# 本表是动作面: 命中的格子在入池前被跳过 (且在写 scored_posts 之前 —— 排除是**可撤销**的)。


def pair_exclude_set(conn, sub_id: int) -> set:
    """该订阅声明的 (词, sub) 排除格 -> {(kw_lower, sub_lower)}。

    读失败返回空集 (排除是优化, 绝不能因为它挂掉整条管线)。
    表不存在也返回空集 —— 旧库/开发库不必先跑 DDL。
    """
    try:
        return {(str(r[0] or "").lower(), str(r[1] or "").lower())
                for r in conn.execute(
                    # 判空两种写法都认 (空串与 NULL) —— 见 mcp_server.vibe_pair_exclude 的实测坑:
                    #   只写 removed_at IS NULL 会漏掉插入时的空字符串, 排除格看起来"没生效"。
                    "SELECT kw, sub FROM pair_kw_exclude WHERE sub_id=? "
                    "AND (removed_at IS NULL OR removed_at='')",
                    (sub_id,)).fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def is_excluded(excl, kw, sub) -> bool:
    """某个 (词, sub) 是否被调用方声明排除 —— 纯函数, 可离线单测。"""
    if not excl:
        return False
    return (str(kw or "").lower(), str(sub or "").lower()) in excl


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
    _excl = pair_exclude_set(c, sub_id)   # 调用方声明的 (词 x sub) 排除格
    _n_excl = 0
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
            # (词 x sub) 排除格: 在写 scored_posts **之前**跳过 —— 排除可撤销,
            #   撤销后这些帖应当还能被重新考虑 (写进 scored_posts 就再也回不来了)。
            if is_excluded(_excl, _kw, _psub):
                _n_excl += 1
                continue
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
                "(sub_id, api_key, url, url_hash, title, body, subreddit, score, reason, intent, status, created_at, kw, kw_type, comment_id, delivered_at, sent_at, post_utc) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                 "", "",
                 # 2026-09-24 (新鲜层): **发帖时间** —— 交付排序靠它把"刚发的帖"顶到本 sub 最前
                 # (见 pipeline/lead_order.py 的新鲜优先轮转)。取不到写 0 = 不新鲜 (维持 FIFO)。
                 int(p.get("created_utc") or 0)))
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
    _cstats: dict = {}
    comments_pooled = _match_comments(pid, comment_kws, info, sub_id,
                                      comment_kws, subs=subs, stats=_cstats)
    if comments_pooled:
        pooled += comments_pooled
    return {"ok": True, "sub_id": sub_id, "kws": len(kws), "matched": len(posts),
            "scored": 0, "pooled": pooled, "mode": "raw",
            "comments_pooled": comments_pooled,
            # P2: 入库前被质量闸丢弃的评论数 (按原因分桶) —— 出参可观测,
            #   便于"修完占比应显著下降"的验收与巡检对账。
            "comments_dropped": _cstats.get("comments_dropped") or {},
            # 本轮因 (词 x sub) 排除格少捞的条数 —— 可见、可对账
            "excluded_pairs_skipped": _n_excl,
            "t": round(time.time() - t0, 1)}


def _match_comments(product_id: int, kws: list[str], info: dict, sub_id: int,
                    all_kws: list[str], subs: list[str] | None = None,
                    stats: dict | None = None) -> int:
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
    2026-09-18 (P2, owner 已拍板): **入库前**过质量闸 —— ① author=AutoModerator
    ② 正文命中 bot 签名指纹 ③ 完全相同正文 (仅去首尾空白) 只留最早一条;
    统计走 stats 出参 (入库即 drop 的条数按原因分桶), 见 comment_guard。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline import comment_guard as cg
    from vibedollar_v2.pipeline.feedback import record_kw
    n_pooled = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    seen_urls = set()
    # P2: 本批已收的正文指纹 + 库内**同一订阅**可交付评论候选的正文指纹。
    #   ⚠️ 去重范围 = **本订阅 (sub_id)**, 不是全库 —— 这不是随手选的:
    #     · 评论水位本身就是 per-(product_id, sub_id) (2026-09-15 owner 决策,
    #       见 tests/test_comment_watermark.py T2/T7): 同一产品的**两个订阅**、
    #       以及不同产品, **本来就该各自拿到同一条评论** (各自独立成池、独立计费);
    #     · 若按全库去重, 先入池的那个产品会把评论"吃掉", 其他客户再也拿不到 ——
    #       那正是 2026-09-15 刚修掉的错误 (只是从水位挪到了去重上)。
    #   而 P2 实测到的重复 (10 条里 5 条正文相同) 全部发生在**同一次领取、同一个
    #   订阅**里 → 按订阅去重正好覆盖该症状, 又不跨池饿死别人。
    #   被标记不可交付的行不参与去重 (它们不占位)。
    seen_bodies: set[str] = set()
    existing_bodies: set[str] = set()
    n_dropped: dict[str, int] = {}
    try:
        c = post_store._conn()
        try:
            try:
                for _r in c.execute(
                        "SELECT body_hash FROM lead_pool WHERE sub_id=? "
                        "AND kw_type='comment' AND COALESCE(body_hash,'')<>'' "
                        "AND COALESCE(nondeliverable_reason,'')=''",
                        (sub_id,)).fetchall():
                    existing_bodies.add(str(_r[0]))
            except Exception:  # noqa: BLE001 — 去重集取不到 → 退化为"不去重"(只多不漏)
                existing_bodies = set()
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
                    # ── P2 (2026-09-18 owner 已拍板): bot/样板**不入池** ──────────
                    # ① 作者 = AutoModerator ② 正文命中 bot 签名指纹 —— 常量表在
                    # comment_guard (唯一扩展点)。判定必须在 INSERT **之前**: 不入池
                    # 就不会被领取、也就不会产生 first_claimed_at (= 计费点)。
                    _cbody = cm.get("body") or ""
                    _why = cg.drop_reason(cm.get("author"), _cbody)
                    if _why:
                        n_dropped[_why] = n_dropped.get(_why, 0) + 1
                        continue
                    # ③ **完全相同正文**去重 (归一化仅去首尾空白; 只保留最早一条)。
                    #   最早 = 库里已存在的那条 (先入池者), 本轮批内用 seen_bodies 兜住。
                    #   body_hash 建在 lead_pool 上 (idx_lead_pool_comment_bodyhash),
                    #   所以每条只是一次索引命中 —— 不去扫 comment_store 大表。
                    _bh = cg.body_hash(_cbody)
                    if _bh and (_bh in seen_bodies or _bh in existing_bodies):
                        n_dropped[cg.NONDELIVERABLE_DUP_BODY] =                             n_dropped.get(cg.NONDELIVERABLE_DUP_BODY, 0) + 1
                        continue
                    body = _cbody[:120]
                    title = body if body else "comment"
                    cur = c.execute(
                        "INSERT OR IGNORE INTO lead_pool "
                        "(sub_id, api_key, url, url_hash, title, body, subreddit, score, reason, intent, "
                        "status, created_at, kw, comment_id, kw_type, delivered_at, sent_at, body_hash) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sub_id, info["api_key"], url, _url_hash(url), title,
                         # C5: 同帖候选 —— new 不存正文 (领取时按 comment_id 从
                         # comment_store 附着; title 已保留评论片段供列表展示)
                         "", cm.get("sub") or "", 0,
                         f"评论线索 (词: {kw})", "unknown", "new", now, kw,
                         cm.get("comment_id") or "", "comment",
                         "", "", _bh))  # §13.12: delivered_at/sent_at 显式写; P2: 正文指纹
                    if cur.rowcount:
                        n_pooled += 1
                        if _bh:
                            seen_bodies.add(_bh)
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
    if stats is not None:      # P2: 出参 —— 入库前丢弃的条数 (按原因分桶, 见 comment_guard)
        stats["comments_dropped"] = dict(n_dropped)
    return n_pooled
