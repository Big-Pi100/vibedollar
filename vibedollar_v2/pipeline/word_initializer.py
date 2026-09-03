#!/usr/bin/env python3
"""V3 专属词表批量初始化 (2026-08-20 用户定稿 A 方案)。

背景: V3 迁移后专属词表被语义错配清洗, 每产品只剩 1-3 词 → FTS 候选少 → 日线缺口。
一次性批量初始化: LLM 基于产品描述生成 25 个目标客户搜索词 → add_kw 灌入专属词表。

用法: python -m vibedollar_v2.pipeline.word_initializer --product "..." [--dry-run]
"""
import json
from vibedollar_v2.pipeline.db import db_conn
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

INIT_KW_COUNT = 20   # 每产品实体词数 (2026-09-03 两步召回: 实体词少而精 — 召回层)

# 2026-09-03 两步召回重构: 词表只生成【实体核心名词短语】— 召回层保证不跑偏。
# (原混合长尾 "cheap alternative to nail salon" → kw_query 截 2 词丢实体 → FTS
#  召回无关帖 → LLM 全低分 → 0 入池 — sub345 诊断教训。需求动机过滤交给
#  signal_lexicon 通用信号层, 不再揉进词表。)
# v2 (2026-09-03 scorer-context-fix 后续): 实体域从【产品侧】改为【客户侧】—
# 潜在客户不谈论产品 (sub345 教训: 20 个机器词全 0 命中), 他们谈论自己正在做的
# 事/用的品类/想解决的问题对象。实体词 = 客户语境词, 帖子里真实会出现。
ENTITY_PROMPT = """你是 Reddit 获客关键词研究员。基于产品描述, 生成目标客户在 Reddit 帖子里
【实际谈论的场景/行为/品类的名词短语】——指代"客户正在做的事 / 用的东西 / 想解决
的问题对象", 而不是指代你产品的词 (潜在客户不会在帖子里谈论你的产品, 直接点名
产品的是成交客户)。

规则:
- 只输出【名词短语】(1-4 词, 客户语境: 他们在做的行为 / 用的品类 / 想买的东西)
- 不是产品名 / 品牌 / 设备词 (例: AI 美甲机产品不要生成 "nail painting machine",
  要生成客户会说的 "gel nails" / "builder gel" / "press on nails" / "nail stamping")
- 是 Reddit 标题/正文真实会出现的说法, 覆盖: 品类泛称 / 场景说法 / 行为说法
- 例 (AI 美甲机 → 客户在家做美甲的品类/行为): "gel nails" / "builder gel" /
  "press on nails" / "nail stamping" / "acrylic nails" / "nail polish" / "home manicure"
- 例 (客户调研 SaaS → 客户在做的增长行为): "cold email" / "lead generation" /
  "customer discovery" / "app store ranking"
- 不要自己产品品牌名, 不要泛词 (reddit/help/tool/machine/software), 不要完整句子
- 全部小写英文

只输出 JSON 数组, 如: ["gel nails", "builder gel", ...]
"""


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _gen_kws(product: str, cfg, n: int = INIT_KW_COUNT) -> list[str]:
    """LLM 生成 n 个实体词 (两步召回 — 2026-09-03)。失败返回 []。"""
    from pipeline.llm import call_llm
    context = f"产品: {product}\n请生成 {n} 个产品/品类实体名词短语:"
    try:
        out = call_llm(ENTITY_PROMPT, context, cfg, max_tokens=1024, timeout=60)
        if isinstance(out, dict) and out.get("error"):
            return []
        # 容错 (2026-08-20): LLM 可能返回对象 {"keywords": [...]} 而非纯数组
        if isinstance(out, dict):
            for key in ("keywords", "kws", "words", "phrases"):
                if isinstance(out.get(key), list):
                    out = out[key]
                    break
            else:
                return []
        if isinstance(out, str):
            import re
            m = re.search(r"\[.*\]", out, re.S)
            out = json.loads(m.group(0)) if m else []
        if not isinstance(out, list):
            return []
        return [str(k).strip().lower() for k in out if k and str(k).strip()]
    except Exception as e:  # noqa: BLE001
        print(f"  LLM 失败: {str(e)[:80]}")
        return []


def init_product(product_id: int, product: str, cfg, dry_run: bool = False) -> dict:
    """批量初始化: 生成 n 词 → add_kw 灌入 (幂等, 已存在跳过)。"""
    from vibedollar_v2.pipeline import word_pool
    kws = _gen_kws(product, cfg)
    if not kws:
        return {"product": product[:30], "ok": False, "reason": "llm empty"}
    # 去重 + 过滤已在词表的 (用 word_pool._conn 幂等建表)
    c = word_pool._conn()
    try:
        existing = {r[0] for r in c.execute(
            "SELECT kw FROM product_keywords WHERE product_id=? AND status='active'",
            (product_id,)).fetchall()}
    finally:
        c.close()
    fresh = [k for k in dict.fromkeys(kws) if k not in existing][:INIT_KW_COUNT]
    if dry_run:
        return {"product": product[:30], "ok": True, "dry_run": True,
                "generated": len(fresh), "kws": fresh}
    added = 0
    for k in fresh:
        if word_pool.add_kw(product_id, k, kw_type="entity").get("ok"):
            added += 1
    return {"product": product[:30], "ok": True, "added": added,
            "kw_type": "entity", "existing": len(existing), "kws": fresh[:5]}


if __name__ == "__main__":
    import argparse
    from pipeline.config import Config
    env = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT / "prompts")
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True)
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    r = init_product(a.pid, a.product, cfg, a.dry_run)
    print(json.dumps(r, ensure_ascii=False, indent=1)[:1000])
